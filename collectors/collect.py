"""Earth Data Hub batch entry point for PlanetScope and Landsat."""

import argparse
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from shapely import force_2d
from shapely.errors import ShapelyError
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from collector_io import CollectionError


LANDSAT_DEFAULT_BANDS = ("red", "green", "blue", "nir08")
LANDSAT_BANDS = frozenset((*LANDSAT_DEFAULT_BANDS, "coastal", "swir16", "swir22", "qa_pixel", "qa_radsat"))


def parse_geometry(args):
    if args.bbox:
        west, south, east, north = map(float, args.bbox.split(","))
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError("invalid bounding box")
        geometry = box(west, south, east, north)
    else:
        geojson = json.loads(args.aoi_json)
        geometry = shape(geojson["geometry"] if geojson["type"] == "Feature" else geojson)
        # The map combines selected fields into a MultiPolygon, which can have overlapping parts.
        if geometry.geom_type == "MultiPolygon" and all(polygon.is_valid for polygon in geometry.geoms):
            geometry = unary_union(geometry.geoms)

    if not geometry.is_valid or geometry.is_empty or geometry.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError("invalid polygon")

    west, south, east, north = geometry.bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("AOI outside WGS84 bounds")
    return force_2d(geometry)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("planetscope", "landsat"), required=True)
    aoi = parser.add_mutually_exclusive_group(required=True)
    aoi.add_argument("--bbox", help="West,south,east,north in WGS84. Use --bbox=W,S,E,N.")
    aoi.add_argument("--aoi-json", help="Inline WGS84 Polygon or MultiPolygon, optionally as a GeoJSON Feature.")
    parser.add_argument("--start", required=True, type=date.fromisoformat, help="Inclusive UTC date, YYYY-MM-DD.")
    parser.add_argument("--end", required=True, type=date.fromisoformat, help="Inclusive UTC date, YYYY-MM-DD.")
    parser.add_argument("--output", required=True, type=Path, help="Output directory.")
    parser.add_argument("--cloud-max", type=float, default=20, help="Maximum scene cloud cover in percent.")
    parser.add_argument("--max-scenes", type=int, default=10)
    parser.add_argument("--bands", help="Comma-separated Landsat STAC asset keys.")
    parser.add_argument("--dry-run", action="store_true", help="Write a scene manifest after catalog search.")
    args = parser.parse_args(argv)

    if args.start > args.end or args.end == date.max:
        parser.error("Provide an inclusive date range with start on or before end.")
    if not 0 <= args.cloud_max <= 100 or args.max_scenes < 1:
        parser.error("Cloud cover must be between 0 and 100 and max scenes must be positive.")
    try:
        args.geometry = parse_geometry(args)
    except (ValueError, TypeError, KeyError, AttributeError, ShapelyError):
        parser.error("Provide a valid WGS84 bounding box, Polygon, or MultiPolygon.")

    if args.source == "landsat":
        args.bands = tuple(dict.fromkeys(args.bands.split(","))) if args.bands is not None else LANDSAT_DEFAULT_BANDS
        if not set(args.bands) <= LANDSAT_BANDS:
            parser.error(f"Landsat bands must be chosen from {', '.join(sorted(LANDSAT_BANDS))}.")
    elif args.bands is not None:
        parser.error("PlanetScope uses the analytic_sr_udm2 product bundle.")

    args.start_utc = datetime.combine(args.start, time.min, tzinfo=timezone.utc)
    args.end_utc = datetime.combine(args.end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    args.output = args.output.expanduser().resolve()
    return args


def main(argv=None):
    args = parse_args(argv)
    manifest = {
        "source": args.source,
        "aoi": mapping(args.geometry),
        "start_date": args.start.isoformat(),
        "end_date": args.end.isoformat(),
        "cloud_max_percent": args.cloud_max,
        "max_scenes": args.max_scenes,
        "dry_run": args.dry_run,
    }

    try:
        args.output.mkdir(parents=True, exist_ok=True)
        if args.source == "planetscope":
            from collect_planetscope import collect_planetscope

            collect_planetscope(args, manifest)
        else:
            from collect_landsat import collect_landsat

            collect_landsat(args, manifest)
    except CollectionError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        # SDK/HTTP exception text can include credential-bearing URLs.
        raise SystemExit(f"{args.source} collection failed ({type(error).__name__}).") from None


if __name__ == "__main__":
    main()
