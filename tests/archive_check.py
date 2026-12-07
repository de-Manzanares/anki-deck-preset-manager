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
            archive.extractall(addons / PACKAGE)

        # Isolated mode excludes the checkout, PYTHONPATH, and user site packages.
        subprocess.run(
            [
                sys.executable, "-I", "-c",
                """
import importlib
from pathlib import Path
import sys

package, version = sys.argv[1:]
addons = Path.cwd()
sys.path.insert(0, str(addons))
addon = importlib.import_module(package)
assert Path(addon.__file__).resolve() == addons / package / "__init__.py", addon.__file__
assert addon.__version__ == version, (addon.__version__, version)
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
