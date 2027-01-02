from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
LAUNCH_SCRIPT = REPO_ROOT / "scripts" / "launch_omegaclaw.sh"
KEY_SHAPES = re.compile(
    rb"\b(?:sk|ztc|ztp|dev)_[A-Za-z0-9]{24,}"
    rb"|mongodb(?:\+srv)?://[^\s:/@]+:[^\s@]+@"
)


class RepoSecretTests(unittest.TestCase):
    def test_no_key_shaped_strings_in_tracked_files(self) -> None:
        listing = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True
        )
        if listing.returncode != 0:
            self.skipTest("not a git checkout")
        # Only name the file: the failure message must not repeat the key.
        offenders = [
            name
            for name in listing.stdout.decode().split("\0")
            if name
            and (REPO_ROOT / name).is_file()
            and KEY_SHAPES.search((REPO_ROOT / name).read_bytes())
        ]
        self.assertEqual(offenders, [])

    def test_env_files_are_ignored_but_examples_are_not(self) -> None:
        def ignored(name: str) -> bool:
            return (
                subprocess.run(
                    ["git", "check-ignore", "-q", "--no-index", name], cwd=REPO_ROOT
                ).returncode
                == 0
            )

        self.assertTrue(ignored("LA_Hacks/backend_service/.env"))
        self.assertTrue(ignored("LA_Hacks/backend_service/.env.local"))
        self.assertTrue(ignored("superblock-ui/.env.production"))
        self.assertFalse(ignored("LA_Hacks/backend_service/.env.local.example"))
        self.assertFalse(ignored("superblock-ui/.env.local.example"))


class LaunchScriptTests(unittest.TestCase):
    def run_script(self, key: str | None) -> tuple[subprocess.CompletedProcess, str]:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "docker.log"
            docker = Path(tmp) / "docker"
            docker.write_text(f'#!/bin/sh\necho "args=$* key=${{APIKEY:-}}" >> "{log}"\n')
            docker.chmod(0o755)
            env = {"PATH": f"{tmp}:{os.environ['PATH']}"}
            if key is not None:
                env["ASI_ONE_API_KEY"] = key
            result = subprocess.run(
                ["bash", str(LAUNCH_SCRIPT)], env=env, capture_output=True, text=True
            )
            return result, log.read_text() if log.exists() else ""

    def test_stops_with_a_clear_error_without_a_key(self) -> None:
        for key in (None, ""):
            result, docker_calls = self.run_script(key)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Set ASI_ONE_API_KEY", result.stderr)
            self.assertEqual(docker_calls, "")

    def test_passes_the_key_through_the_environment_only(self) -> None:
        result, docker_calls = self.run_script("placeholder")
        self.assertEqual(result.returncode, 0, result.stderr)
        run_line = docker_calls.splitlines()[-1]
        args, _, passed_key = run_line.partition(" key=")
        self.assertIn("-e APIKEY ", args)
        self.assertNotIn("placeholder", args)
        self.assertEqual(passed_key, "placeholder")


if __name__ == "__main__":
    unittest.main()
