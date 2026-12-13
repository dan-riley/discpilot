import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from discpilot.catalog.cache import FileCache


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = FileCache(Path(self._tmp.name))

    def test_set_then_get_returns_the_value(self):
        self.cache.set("ns", "key", {"a": 1, "b": [1, 2]})
        self.assertEqual(self.cache.get("ns", "key", 30), {"a": 1, "b": [1, 2]})

    def test_get_missing_returns_none(self):
        self.assertIsNone(self.cache.get("ns", "key", 30))

    def test_namespaces_do_not_share_keys(self):
        self.cache.set("one", "key", {"n": 1})
        self.cache.set("two", "key", {"n": 2})
        self.assertEqual(self.cache.get("one", "key", 30), {"n": 1})
        self.assertEqual(self.cache.get("two", "key", 30), {"n": 2})

    def test_expired_entry_is_dropped(self):
        self.cache.set("ns", "key", {"n": 1})
        path = self._entry_path("ns", "key")
        payload = json.loads(path.read_text())
        payload["fetched_at"] = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        path.write_text(json.dumps(payload))
        self.assertIsNone(self.cache.get("ns", "key", 30))
        self.assertFalse(path.exists())

    def test_corrupt_entry_is_dropped(self):
        path = self._entry_path("ns", "key")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json")
        self.assertIsNone(self.cache.get("ns", "key", 30))
        self.assertFalse(path.exists())

    def _entry_path(self, namespace, key):
        return self.cache.root / namespace / (key + ".json")


class HashKeyTests(unittest.TestCase):
    def test_hash_key_is_stable_and_input_dependent(self):
        self.assertEqual(FileCache.hash_key("film|1"), FileCache.hash_key("film|1"))
        self.assertNotEqual(FileCache.hash_key("film|1"), FileCache.hash_key("film|2"))
        self.assertEqual(len(FileCache.hash_key("x")), 40)


class VersionMarkerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = FileCache(Path(self._tmp.name))

    def test_entries_survive_while_version_matches(self):
        self.cache.ensure_version("ns", "v1")
        self.cache.set("ns", "key", {"n": 1})
        self.cache.ensure_version("ns", "v1")
        self.assertEqual(self.cache.get("ns", "key", 30), {"n": 1})

    def test_version_change_wipes_the_namespace(self):
        self.cache.ensure_version("ns", "v1")
        self.cache.set("ns", "key", {"n": 1})
        self.cache.ensure_version("ns", "v2")
        self.assertIsNone(self.cache.get("ns", "key", 30))
        marker = self.cache.root / "ns" / "_version.txt"
        self.assertEqual(marker.read_text(), "v2")

    def test_missing_marker_is_treated_as_stale(self):
        # A namespace written before versioning existed may predate the current shape.
        ns_dir = self.cache.root / "ns"
        ns_dir.mkdir(parents=True)
        (ns_dir / "old.json").write_text("{}")
        self.cache.ensure_version("ns", "v1")
        self.assertFalse((ns_dir / "old.json").exists())


if __name__ == "__main__":
    unittest.main()