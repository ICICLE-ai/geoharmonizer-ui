"""Regression checks for quota-sensitive PlanetScope collection behavior."""

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from shapely.geometry import mapping

from collect import main, parse_args
from collect_planetscope import collect_planetscope, read_planet_key
from collector_io import CollectionError


class PlanetScopeCollectionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.output = Path(temp)
        self.argv = [
            "--source", "planetscope", "--bbox=-83.1,39.9,-83,40",
            "--start", "2025-06-01", "--end", "2025-06-01", "--output", temp,
        ]
        self.args = parse_args(self.argv)
        self.manifest = {"aoi": mapping(self.args.geometry)}
        self.client = MagicMock()
        self.client.data.search.return_value = [{
            "id": "example-scene",
            "geometry": self.manifest["aoi"],
            "properties": {"acquired": "2025-06-01T12:00:00Z", "cloud_cover": 0.02},
        }]
        self.client.orders.create_order.return_value = {"id": "example-order"}
        self.client.orders.wait.return_value = "success"
        self.enterContext(patch("collect_planetscope.read_planet_key", return_value="test-credential"))
        self.enterContext(patch("collect_planetscope.Planet", return_value=self.client))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_dry_run_only_searches_and_writes_plan(self):
        main([*self.argv, "--dry-run"])
        self.client.data.search.assert_called_once()
        self.client.orders.create_order.assert_not_called()
        self.client.orders.download_order.assert_not_called()
        manifest = json.loads((self.output / "dry-run.json").read_text())
        self.assertEqual(manifest["scenes"][0]["id"], "example-scene")
        self.assertAlmostEqual(manifest["aoi_coverage_fraction"], 1)

    def test_retry_resumes_existing_order(self):
        def download_order(order_id, directory):
            self.assertEqual(order_id, "example-order")
            path = directory / "example.tif"
            path.write_bytes(b"sample")
            if self.client.orders.download_order.call_count == 1:
                raise TimeoutError
            return [path]

        self.client.orders.download_order.side_effect = download_order
        with self.assertRaises(TimeoutError):
            collect_planetscope(self.args, self.manifest)
        self.assertFalse((self.output / "downloads").exists())
        collect_planetscope(self.args, self.manifest)
        collect_planetscope(self.args, self.manifest)
        self.client.orders.create_order.assert_called_once()
        self.assertEqual(self.client.orders.download_order.call_count, 2)
        self.assertEqual(json.loads((self.output / "collection.json").read_text())["order_id"], "example-order")
        self.assertEqual((self.output / "downloads/example.tif").read_bytes(), b"sample")

    def test_ambiguous_order_failure_suppresses_duplicate_on_retry(self):
        self.client.orders.create_order.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            collect_planetscope(self.args, self.manifest)
        with self.assertRaisesRegex(CollectionError, "Check Planet Orders for"):
            collect_planetscope(self.args, self.manifest)
        self.client.orders.create_order.assert_called_once()

    def test_key_requires_private_permissions(self):
        path = self.output / ".config/geoharmonizer/planet-api-key"
        path.parent.mkdir(parents=True)
        path.write_text("test-credential\n")
        with patch("collect_planetscope.Path.home", return_value=self.output):
            path.chmod(0o644)
            with self.assertRaisesRegex(CollectionError, "permissions 0600"):
                read_planet_key()
            path.chmod(0o600)
            self.assertEqual(read_planet_key(), "test-credential")


if __name__ == "__main__":
    unittest.main()
