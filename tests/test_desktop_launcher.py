"""Test the public Desktop command without starting Anki."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


class DesktopLauncherTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.base = directory / "disposable base"
        self.env = {
            **os.environ,
            "PATH": str(directory),
            "PYTHONPATH": str(directory),
            "DISPLAY": ":1",
            "XAUTHORITY": "/inherited/xauthority",
            "WAYLAND_DISPLAY": "wayland-0",
            "QT_QPA_PLATFORM": "wayland",
            "ANKI_SINGLE_INSTANCE_KEY": "existing-anki",
        }
        # Keep the baseline and all failure cases away from a real Anki launch.
        (directory / "aqt.py").write_text('raise AssertionError("Anki was imported")\n')

    def executable(self, name, script):
        path = self.base.parent / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o700)

    def run_desktop_command(self):
        result = subprocess.run(
            [sys.executable, "-m", "tests.desktop_check", str(self.base), "rollover_timer"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertFalse(self.base.exists(), result)
        self.assertNotIn("Anki was imported", result.stderr)
        return result

    def test_uses_virtual_display_and_fresh_instance_key(self):
        self.executable("xvfb-run", '''
            printf '%s\\n' "$DISPLAY" "$XAUTHORITY" "$WAYLAND_DISPLAY" \
                "$QT_QPA_PLATFORM" "$ANKI_SINGLE_INSTANCE_KEY" "$@"
        ''')
        first = self.run_desktop_command()
        self.assertEqual(first.returncode, 0, first.stderr)
        display, xauthority, wayland, platform, key, *args = first.stdout.splitlines()
        self.assertEqual((display, xauthority, wayland, platform), ("", "", "", "xcb"))
        self.assertTrue(key)
        self.assertNotEqual(key, self.env["ANKI_SINGLE_INSTANCE_KEY"])
        self.assertIn("--auto-servernum", args)
        self.assertEqual(args[-2:], [str(self.base), "rollover_timer"])

        second = self.run_desktop_command()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertNotEqual(key, second.stdout.splitlines()[4])

    def test_missing_launcher_stops_before_opening_anki(self):
        result = self.run_desktop_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("xvfb-run", result.stderr)
        self.assertIn("install", result.stderr.lower())

    def test_launcher_failure_stops_before_opening_anki(self):
        self.executable("xvfb-run", 'printf "%s\\n" "Xvfb failed to start" >&2\nexit 1')
        result = self.run_desktop_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Xvfb failed to start", result.stderr)

    def hand_off_to_display(self):
        self.executable("xvfb-run", '''
            shift
            shift 2
            DISPLAY=:65533 XAUTHORITY=/temporary/xauthority exec "$@"
        ''')

    def test_unreachable_display_stops_before_opening_anki(self):
        self.hand_off_to_display()
        self.executable("xauth", 'printf "%s\\n" "matching authority entry"')
        self.executable("xdpyinfo", "exit 1")
        result = self.run_desktop_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Xvfb display", result.stderr)
        self.assertIn(":65533", result.stderr)

    def test_reachable_display_without_matching_authority_stops_before_opening_anki(self):
        self.hand_off_to_display()
        self.executable("xauth", 'test "$1" = nlist && test "$2" = :65533')
        self.executable("xdpyinfo", "exit 0")
        result = self.run_desktop_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Xvfb display", result.stderr)
        self.assertIn(":65533", result.stderr)
