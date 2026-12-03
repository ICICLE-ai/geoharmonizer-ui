"""Search for PlanetScope scenes and download imagery clipped to the selected AOI."""

import errno
import hashlib
import json
import os
import stat
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from planet import Auth, Planet, Session, data_filter, order_request
from pyproj import Transformer
from shapely import get_num_coordinates, make_valid
from shapely.geometry import GeometryCollection, shape
from shapely.ops import transform

from collector_io import CollectionError, write_manifest


BUNDLE = "analytic_sr_udm2"
TARGET_COVERAGE = 0.95
SEARCH_LIMIT = 800


def read_planet_key():
    path = Path.home() / ".config/geoharmonizer/planet-api-key"
    try:
        # Check the opened file itself and reject symlinks and named pipes.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise CollectionError("The Planet key file must be owned by the job user with permissions 0600.")
            key = handle.read(4096).strip()
    except (OSError, UnicodeError):
        raise CollectionError(
            "Get a Planet API key from Planet Labs and save it in ~/.config/geoharmonizer/planet-api-key on the execution system."
        ) from None
    if not key or any(character.isspace() for character in key):
        raise CollectionError("The Planet key file must contain one API key.")
    return key


def plan_scenes(items, geometry, max_scenes):
    # Measure the additional AOI coverage of each scene in equal-area coordinates.
    project = Transformer.from_crs(4326, 6933, always_xy=True).transform
    aoi = transform(project, geometry)
    candidates = []
    for item in items:
        if not item.get("id") or not item.get("geometry"):
            continue
        intersection = aoi.intersection(make_valid(transform(project, shape(item["geometry"]))))
        if intersection.area > 0:
            cloud = item["properties"].get("cloud_cover")
            candidates.append((item, intersection, cloud if cloud is not None else 1.0))

    selected = []
    covered = GeometryCollection()
    while candidates and len(selected) < max_scenes and covered.area < TARGET_COVERAGE * aoi.area:
        scores = [intersection.difference(covered).area for _, intersection, _ in candidates]
        best = max(range(len(scores)), key=lambda index: (scores[index], -candidates[index][2]))
        if scores[best] <= 0:
            break
        item, intersection, cloud = candidates.pop(best)
        selected.append({
            "id": item["id"],
            "datetime": item["properties"].get("acquired"),
            "cloud_cover_percent": 100 * cloud,
            "aoi_coverage_fraction": intersection.area / aoi.area,
        })
        covered = covered.union(intersection)

    return selected, min(1.0, covered.area / aoi.area)


def get_plan(client, args, manifest):
    search_filter = data_filter.and_filter([
        data_filter.permission_filter(),
        data_filter.asset_filter(["ortho_analytic_4b_sr"]),
        data_filter.asset_filter(["ortho_udm2"]),
        data_filter.date_range_filter("acquired", gte=args.start_utc, lt=args.end_utc),
        data_filter.range_filter("cloud_cover", lte=args.cloud_max / 100),
    ])
    items = client.data.search(["PSScene"], geometry=manifest["aoi"], search_filter=search_filter, limit=SEARCH_LIMIT)
    scenes, coverage = plan_scenes(items, args.geometry, args.max_scenes)
    print(f"Selected {len(scenes)} PlanetScope scenes covering {coverage:.1%} of the AOI by footprint.", flush=True)
    return {**manifest, "scenes": scenes, "aoi_coverage_fraction": coverage}


def collect_planetscope(args, manifest):
    if get_num_coordinates(args.geometry) > 1500:
        raise CollectionError("PlanetScope supports up to 1,500 AOI vertices. Select Bounding Box or simplify the AOI.")

    manifest["bundle"] = BUNDLE
    client = Planet(Session(Auth.from_key(key=read_planet_key())))
    if args.dry_run:
        write_manifest(args.output / "dry-run.json", get_plan(client, args, manifest))
        return

    receipt_path = args.output / "collection.json"
    directory = args.output / "downloads"
    request_hash = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt.get("request_hash") != request_hash:
            raise CollectionError("The output directory is already used for a different request. Choose a new directory.")
        if not receipt.get("order_id"):
            raise CollectionError(f"Check Planet Orders for {receipt['order_name']} before submitting another order.")
    else:
        if directory.exists():
            raise CollectionError("The output directory already contains downloads. Choose a new directory.")
        receipt = get_plan(client, args, manifest)
        if not receipt["scenes"]:
            write_manifest(args.output / "no-scenes.json", receipt)
            raise CollectionError("No eligible PlanetScope scenes matched the request.")

        order_name = f"earth-data-hub-{uuid.uuid4().hex}"
        request = order_request.build_request(
            name=order_name,
            products=[order_request.product([scene["id"] for scene in receipt["scenes"]], BUNDLE, "PSScene")],
            tools=[order_request.clip_tool(manifest["aoi"])],
        )
        receipt.update(request_hash=request_hash, order_name=order_name, order_id=None)
        # Reserve the directory before creating a quota-consuming order. Keep its name if the result is uncertain.
        try:
            with receipt_path.open("x", encoding="utf-8") as handle:
                json.dump(receipt, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError:
            raise CollectionError("Another collection already reserved this output directory.") from None
        print(f"Creating Planet order {order_name}.", flush=True)
        receipt["order_id"] = client.orders.create_order(request)["id"]
        write_manifest(receipt_path, receipt)

    order_id = receipt["order_id"]
    if directory.is_dir():
        print(f"Planet order {order_id} is already downloaded to {directory}.", flush=True)
        return

    print(f"Waiting for Planet order {order_id}.", flush=True)
    state = client.orders.wait(order_id, delay=15, max_attempts=0)
    if state != "success":
        raise CollectionError(f"Planet order {order_id} ended in state {state}.")

    # The SDK writes directly into the supplied directory. Publish only the completed download.
    with TemporaryDirectory(dir=args.output, prefix=".planet-download-") as staging:
        paths = client.orders.download_order(order_id, directory=Path(staging))
        if not paths:
            raise CollectionError(f"Planet order {order_id} returned no downloadable files.")
        try:
            Path(staging).rename(directory)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not directory.is_dir():
                raise

    print(f"Downloaded {len(paths)} files for Planet order {order_id} to {directory}.", flush=True)
