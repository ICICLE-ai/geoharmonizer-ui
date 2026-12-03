"""Collect Landsat 8/9 Collection 2 Level-2 assets from the Planetary Computer."""

import re
import shutil
from datetime import timedelta

import planetary_computer
import requests
from pystac_client import Client

from collector_io import CollectionError, atomic_file, write_manifest


CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "landsat-c2-l2"


def search_landsat(args, geometry):
    # STAC intervals are inclusive. End at the last microsecond of the requested UTC day.
    end = args.end_utc - timedelta(microseconds=1)
    search = Client.open(CATALOG, timeout=60).search(
        collections=[COLLECTION],
        intersects=geometry,
        datetime=(args.start_utc, end),
        query={"platform": {"in": ["landsat-8", "landsat-9"]}, "eo:cloud_cover": {"lte": args.cloud_max}},
        sortby=[{"field": "properties.eo:cloud_cover", "direction": "asc"}],
    )
    scenes = []
    seen = set()
    for item in search.items():
        if item.id in seen or not set(args.bands) <= item.assets.keys():
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]+", item.id):
            raise CollectionError("The Landsat catalog returned an invalid scene ID.")
        scenes.append(item)
        seen.add(item.id)
        if len(scenes) == args.max_scenes:
            break
    return scenes


def download_asset(session, href, destination):
    if destination.is_file() and destination.stat().st_size > 0:
        return

    # SAS URLs are short-lived and are only used in memory to fetch an asset.
    signed_url = planetary_computer.sign_url(href)
    with session.get(signed_url, stream=True, timeout=(30, 120)) as response:
        response.raise_for_status()
        with atomic_file(destination, "wb") as handle:
            shutil.copyfileobj(response.raw, handle, length=1024 * 1024)
            expected = response.headers.get("Content-Length")
            if not handle.tell() or (expected and handle.tell() != int(expected)):
                raise CollectionError("A Landsat asset download was incomplete. Retry the same request.")


def collect_landsat(args, manifest):
    items = search_landsat(args, manifest["aoi"])
    scenes = [
        {
            "id": item.id,
            "platform": item.properties["platform"],
            "datetime": item.properties["datetime"],
            "cloud_cover_percent": item.properties["eo:cloud_cover"],
            "assets": {band: f"{item.id}/{band}.tif" for band in args.bands},
        }
        for item in items
    ]
    print(f"Selected {len(scenes)} Landsat scenes.", flush=True)
    manifest.update(collection=COLLECTION, bands=args.bands, scenes=scenes)
    if args.dry_run or not items:
        name = "dry-run.json" if args.dry_run else "no-scenes.json"
        write_manifest(args.output / name, manifest)
        if not args.dry_run:
            raise CollectionError("No Landsat scenes matched the request and requested bands.")
        return

    with requests.Session() as session:
        for item, scene in zip(items, scenes):
            (args.output / item.id).mkdir(exist_ok=True)
            for band, relative_path in scene["assets"].items():
                download_asset(session, item.assets[band].href, args.output / relative_path)
            print(f"Downloaded {item.id}.", flush=True)

    write_manifest(args.output / "collection.json", manifest)
