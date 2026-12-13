"""Fingerprint tests over synthetic disc trees, pinning TheDiscDB's content-hash recipe.

The expected hashes were computed independently of the implementation — MD5 over each file's size
as an 8-byte little-endian integer, files sorted by name — so a recipe change fails here rather
than silently re-identifying every disc.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from discpilot.fingerprint import fingerprint_disc

# Sizes 1000/2000/3000 for 00000/00001/00002.m2ts, hashed in name order.
BLURAY_HASH = "0EE4E3EC735CDA57D46A66E7369A7559"
# VIDEO_TS.BUP=600, VIDEO_TS.IFO=500, VTS_01_0.VOB=7000, VTS_01_1.VOB=8000, hashed in name order.
DVD_HASH = "9E49276AFF20906323D819D04244BBD8"
# The same files plus VIDEO_TS.XML=100 — the old all-files recipe.
DVD_LEGACY_HASH = "E7E951C4F2C2C5A5139260D06CEDDF16"


def _write_file(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * size)


class RootTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)


class BluRayFingerprintTests(RootTestCase):
    def test_stream_files_hash_in_name_order_with_little_endian_sizes(self):
        # Written out of order on purpose: the hash must follow name order, not creation order.
        _write_file(self.root / "BDMV" / "STREAM" / "00002.m2ts", 3000)
        _write_file(self.root / "BDMV" / "STREAM" / "00000.m2ts", 1000)
        _write_file(self.root / "BDMV" / "STREAM" / "00001.m2ts", 2000)

        fingerprint = fingerprint_disc(self.root)

        self.assertEqual(fingerprint.content_hash, BLURAY_HASH)
        self.assertEqual(fingerprint.layout, "bluray")
        self.assertEqual(fingerprint.file_count, 3)
        self.assertIsNone(fingerprint.legacy_hash)

    def test_non_m2ts_files_in_stream_are_ignored(self):
        _write_file(self.root / "BDMV" / "STREAM" / "00000.m2ts", 1000)
        _write_file(self.root / "BDMV" / "STREAM" / "00001.m2ts", 2000)
        _write_file(self.root / "BDMV" / "STREAM" / "00002.m2ts", 3000)
        _write_file(self.root / "BDMV" / "STREAM" / "readme.txt", 500)

        fingerprint = fingerprint_disc(self.root)

        self.assertEqual(fingerprint.content_hash, BLURAY_HASH)
        self.assertEqual(fingerprint.file_count, 3)

    def test_lowercase_layout_and_extensions_still_fingerprint(self):
        _write_file(self.root / "bdmv" / "stream" / "00000.m2ts", 1000)
        _write_file(self.root / "bdmv" / "stream" / "00001.m2ts", 2000)
        _write_file(self.root / "bdmv" / "stream" / "00002.m2ts", 3000)

        self.assertEqual(fingerprint_disc(self.root).content_hash, BLURAY_HASH)


class DvdFingerprintTests(RootTestCase):
    def test_standard_files_hash_and_an_extra_file_yields_the_legacy_hash(self):
        _write_file(self.root / "VIDEO_TS" / "VIDEO_TS.IFO", 500)
        _write_file(self.root / "VIDEO_TS" / "VIDEO_TS.BUP", 600)
        _write_file(self.root / "VIDEO_TS" / "VTS_01_0.VOB", 7000)
        _write_file(self.root / "VIDEO_TS" / "VTS_01_1.VOB", 8000)
        _write_file(self.root / "VIDEO_TS" / "VIDEO_TS.XML", 100)

        fingerprint = fingerprint_disc(self.root)

        self.assertEqual(fingerprint.content_hash, DVD_HASH)
        self.assertEqual(fingerprint.legacy_hash, DVD_LEGACY_HASH)
        self.assertEqual(fingerprint.layout, "dvd")
        self.assertEqual(fingerprint.file_count, 4)

    def test_lowercase_extensions_are_still_standard(self):
        _write_file(self.root / "VIDEO_TS" / "video_ts.ifo", 500)
        _write_file(self.root / "VIDEO_TS" / "video_ts.bup", 600)
        _write_file(self.root / "VIDEO_TS" / "vts_01_0.vob", 7000)
        _write_file(self.root / "VIDEO_TS" / "vts_01_1.vob", 8000)

        self.assertEqual(fingerprint_disc(self.root).content_hash, DVD_HASH)

    def test_standard_only_disc_has_no_legacy_hash(self):
        # The all-files hash equals the filtered one when VIDEO_TS holds only standard files.
        _write_file(self.root / "VIDEO_TS" / "VIDEO_TS.IFO", 500)
        _write_file(self.root / "VIDEO_TS" / "VIDEO_TS.BUP", 600)
        _write_file(self.root / "VIDEO_TS" / "VTS_01_0.VOB", 7000)
        _write_file(self.root / "VIDEO_TS" / "VTS_01_1.VOB", 8000)

        self.assertIsNone(fingerprint_disc(self.root).legacy_hash)


class NoLayoutTests(RootTestCase):
    def test_empty_root_returns_none(self):
        self.assertIsNone(fingerprint_disc(self.root))

    def test_missing_root_returns_none(self):
        self.assertIsNone(fingerprint_disc(self.root / "does" / "not" / "exist"))

    def test_empty_stream_directory_returns_none(self):
        # A BDMV/STREAM with no .m2ts is not a fingerprintable disc; nothing else to try here.
        (self.root / "BDMV" / "STREAM").mkdir(parents=True)
        self.assertIsNone(fingerprint_disc(self.root))

    def test_ambiguous_directory_returns_none(self):
        # Two case-variant folders and no exact "BDMV": guessing would fingerprint the wrong files.
        _write_file(self.root / "bdmv" / "stream" / "00000.m2ts", 1000)
        _write_file(self.root / "BdMv" / "stream" / "00000.m2ts", 1000)
        self.assertIsNone(fingerprint_disc(self.root))


if __name__ == "__main__":
    unittest.main()