from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path


GUARD = Path(__file__).resolve().parents[1] / "scripts" / "verify-caddy-dbby-mainline.sh"


class CaddyMainlineTests(unittest.TestCase):
    def invoke(self, **overrides):
        env = os.environ.copy()
        env.update(
            GITHUB_REPOSITORY="DobbyVPN/outline-server-dbby",
            GITHUB_REF="refs/heads/main",
            GITHUB_EVENT_NAME="workflow_dispatch",
        )
        env.update(overrides)
        return subprocess.run(
            ["bash", str(GUARD)], env=env, text=True, capture_output=True, check=False
        )

    def assert_rejected(self, **overrides):
        result = self.invoke(**overrides)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("require workflow_dispatch", result.stderr)

    def test_main_dispatch_is_accepted(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_main_schedule_is_accepted(self):
        self.assertEqual(self.invoke(GITHUB_EVENT_NAME="schedule").returncode, 0)

    def test_r3_repair_branch_is_rejected(self):
        self.assert_rejected(GITHUB_REF="refs/heads/dobby/caddy-r3-udp-repair")

    def test_tag_dispatch_is_rejected(self):
        self.assert_rejected(GITHUB_REF="refs/tags/caddy-v2.11.7-r3-dbby")

    def test_missing_ref_is_rejected(self):
        self.assert_rejected(GITHUB_REF="")

    def test_another_repository_is_rejected(self):
        self.assert_rejected(GITHUB_REPOSITORY="another/outline-tunnel-server")

    def test_pull_request_cannot_run_release_build(self):
        self.assert_rejected(GITHUB_EVENT_NAME="pull_request")

    def test_push_cannot_run_release_build(self):
        self.assert_rejected(GITHUB_EVENT_NAME="push")


if __name__ == "__main__":
    unittest.main()
