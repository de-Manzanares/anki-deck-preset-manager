"""Launch the Anki Desktop checks on a private virtual display."""

import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


def run_on_virtual_display() -> int:
    display = os.environ.get("DISPLAY")
    try:
        # Some xvfb-run versions hand off an untested display after exhausting retries.
        # Check the launcher's authority entry before contacting any display.
        if not display or not os.environ.get("XAUTHORITY") or not subprocess.check_output(
            ["xauth", "nlist", display]
        ).strip():
            print(f"No Xauthority entry for the Xvfb display ({display or 'unset'}).", file=sys.stderr)
            return 1
        subprocess.run(["xdpyinfo"], stdout=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Cannot verify the Xvfb display ({display}): {error}", file=sys.stderr)
        return 1

    from tests._desktop_check import run_checks

    return run_checks(Path(sys.argv[1]).resolve(), sys.argv[2:])


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python -m tests.desktop_check /path/to/new/disposable/base [check ...]",
              file=sys.stderr)
        return 2

    env = os.environ.copy()
    for name in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY"):
        env.pop(name, None)
    env["QT_QPA_PLATFORM"] = "xcb"
    # Anki's single-instance socket is shared across displays. Set this before importing aqt.
    env["ANKI_SINGLE_INSTANCE_KEY"] = f"anki-desktop-check-{uuid4().hex}"
    # Keep one Xvfb process alive for the initial Desktop process and its restarts.
    child = "from tests.desktop_check import run_on_virtual_display; raise SystemExit(run_on_virtual_display())"
    try:
        return subprocess.call(
            ["xvfb-run", "--auto-servernum", "--error-file", "/dev/stderr",
             sys.executable, "-c", child, *sys.argv[1:]],
            env=env,
        )
    except OSError as error:
        print(f"Cannot run xvfb-run: {error}. Install Xvfb and xauth for Desktop acceptance.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
