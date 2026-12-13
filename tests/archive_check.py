"""Check that an exact .ankiaddon can load without the source checkout."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


PACKAGE = "anki_deck_preset_manager"


def check_archive(artifact: Path) -> None:
    with TemporaryDirectory(prefix="deck-preset-manager-archive-") as directory:
        addons = Path(directory)
        with ZipFile(artifact) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            if manifest["package"] != PACKAGE:
                raise ValueError(f"Unexpected add-on package: {manifest['package']!r}")
            bundled_fsrs = {name for name in archive.namelist() if name.startswith("_fsrs/")}
            expected_fsrs = {
                "_fsrs/__init__.py", "_fsrs/card.py", "_fsrs/rating.py",
                "_fsrs/review_log.py", "_fsrs/scheduler.py", "_fsrs/state.py", "_fsrs/LICENSE",
            }
            if bundled_fsrs != expected_fsrs:
                raise ValueError(f"Unexpected Py-FSRS runtime files: {bundled_fsrs ^ expected_fsrs}")
            archive.extractall(addons / PACKAGE)

        # Isolated mode excludes the checkout, PYTHONPATH, and user site packages.
        subprocess.run(
            [
                sys.executable, "-I", "-c",
                """
from datetime import datetime, timezone
import importlib
from pathlib import Path
import sys

package, version = sys.argv[1:]
addons = Path.cwd()
sys.path.insert(0, str(addons))
addon = importlib.import_module(package)
assert Path(addon.__file__).resolve() == addons / package / "__init__.py", addon.__file__
assert addon.__version__ == version, (addon.__version__, version)
histogram = importlib.import_module(f"{package}.native_histogram")
for filename in ("admitted_chart.js", "forecast_chart.js"):
    source = histogram.histogram_script(filename)
    assert "function installHistogramRequests(" in source, filename
    assert "installHistogramRequests(() =>" in source, filename
    assert (addons / package / filename).read_text(encoding="utf-8").strip() in source
fsrs = importlib.import_module(f"{package}._fsrs")
assert Path(fsrs.__file__).resolve() == addons / package / "_fsrs" / "__init__.py"
assert fsrs.__version__ == "6.3.4"
review_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
card = fsrs.Card(card_id=1, due=review_at)
scheduled, _ = fsrs.Scheduler(enable_fuzzing=False).review_card(card, fsrs.Rating.Good, review_at)
assert scheduled.due > review_at and scheduled.stability == 2.3065
assert "fsrs" not in sys.modules
""",
                PACKAGE, manifest["human_version"],
            ],
            cwd=addons,
            check=True,
        )
    print(f"Archive import passed: {artifact}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    check_archive(parser.parse_args().artifact)


if __name__ == "__main__":
    main()
