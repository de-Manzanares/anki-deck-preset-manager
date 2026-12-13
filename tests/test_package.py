"""Changes to runtime inputs must be reflected in the release archive."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build_addon as builder


class PackageTest(TestCase):
    def setUp(self):
        self.files = {
            name: (Path(builder.PACKAGE) / name).read_bytes()
            for name in builder.RUNTIME_FILES
        }
        self.output = Path(self.enterContext(TemporaryDirectory()))

    def test_build_is_reproducible_and_flat(self):
        version = builder.package_version(self.files)
        first = builder.build(self.files, version, self.output)
        second = builder.build(self.files, version, self.output / "second")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with ZipFile(first) as archive:
            self.assertEqual(archive.namelist(), sorted([*self.files, "manifest.json"]))
            for name, contents in self.files.items():
                self.assertEqual(archive.read(name), contents)

    def test_missing_and_unlisted_files_stop_build(self):
        version = builder.package_version(self.files)
        for name in ("inventory.py", "forecast_chart.js", "admitted_chart.js"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                builder.build({k: v for k, v in self.files.items() if k != name}, version, self.output)
        with self.assertRaisesRegex(ValueError, "new_module.py"):
            builder.build({**self.files, "new_module.py": b""}, version, self.output)

    def test_wrong_requested_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "version"):
            builder.build(self.files, "0.0.0", self.output)
