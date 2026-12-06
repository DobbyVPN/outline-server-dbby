from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCOPE_SCRIPT = ROOT / "scripts" / "verify-caddy-dbby-source-scope.py"
CORE_PATHS = (
    "service/udp.go",
    "service/udp_linux.go",
    "service/udp_other.go",
    "service/udp_test.go",
)


class CaddySourceScopeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="caddy-source-scope-")
        self.addCleanup(self.temp.cleanup)
        self.repository = Path(self.temp.name) / "source"
        self.repository.mkdir()
        self.git("init", "--quiet")
        self.git("config", "user.name", "Build Scope Test")
        self.git("config", "user.email", "build-scope-test@example.invalid")

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.repository), *arguments],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return result.stdout.strip()

    def write(self, path: str, value: str) -> None:
        target = self.repository / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")

    def commit(self, message: str) -> str:
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD")

    def make_history(self) -> tuple[str, str, str]:
        for path in CORE_PATHS:
            self.write(path, "upstream implementation\n")
        self.write("outlinecaddy/go.mod", "module example.invalid/outlinecaddy\n\ngo 1.26.8\n")
        base = self.commit("upstream base")

        for path in CORE_PATHS:
            self.write(path, "locked core repair\n")
        core = self.commit("locked UDP repair")

        self.write("outlinecaddy/packet.go", "package outlinecaddy\n\nconst dbby = true\n")
        source = self.commit("Outline Caddy extension")
        return base, core, source

    def tag(self, name: str, commit: str, *, annotated: bool) -> None:
        if annotated:
            self.git("tag", "-a", name, "-m", "test source tag", commit)
        else:
            self.git("tag", name, commit)

    def run_scope(
        self,
        tag: str,
        source: str,
        base: str,
        core: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(SCOPE_SCRIPT),
                "--source-dir",
                str(self.repository),
                "--source-tag",
                tag,
                "--source-commit",
                source,
                "--upstream-base-commit",
                base,
                "--core-commit",
                core,
            ],
            check=False,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def test_allows_frozen_core_files_and_annotated_or_lightweight_tags(self) -> None:
        base, core, source = self.make_history()
        for tag, annotated in (
            ("outlinecaddy/annotated-test", True),
            ("outlinecaddy/lightweight-test", False),
        ):
            with self.subTest(annotated=annotated):
                self.tag(tag, source, annotated=annotated)
                result = self.run_scope(tag, source, base, core)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("source_changed_paths=5", result.stdout)
                self.assertIn(f"frozen_core_commit={core}", result.stdout)

    def test_accepts_exact_immutable_source_reference(self) -> None:
        base, core, source = self.make_history()
        result = self.run_scope(source, source, base, core)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_allows_owned_recipe_and_workflow_paths(self) -> None:
        base, core, _ = self.make_history()
        self.write("dobby/caddy-dbby.lock.json", "{}\n")
        self.write(".github/workflows/test.yml", "owned CI\n")
        source = self.commit("owned recipe and CI")
        result = self.run_scope(source, source, base, core)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_changes_to_other_root_paths(self) -> None:
        base, core, _ = self.make_history()
        self.write("README.md", "unrelated root change\n")
        source = self.commit("unapproved root change")
        tag = "outlinecaddy/unapproved-root"
        self.tag(tag, source, annotated=True)

        result = self.run_scope(tag, source, base, core)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changes escape the allowed source paths: README.md", result.stderr)

    def test_rejects_core_file_drift_after_locked_core_commit(self) -> None:
        base, core, _ = self.make_history()
        self.write("service/udp_linux.go", "extension-side drift\n")
        source = self.commit("late core file edit")
        tag = "outlinecaddy/core-drift"
        self.tag(tag, source, annotated=False)

        result = self.run_scope(tag, source, base, core)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("frozen core file service/udp_linux.go drifted", result.stderr)

    def test_requires_locked_core_commit_to_be_an_ancestor(self) -> None:
        base, core, _ = self.make_history()
        self.git("checkout", "--quiet", "--detach", base)
        self.write("outlinecaddy/alternate.go", "package outlinecaddy\n")
        source = self.commit("extension commit without core repair")
        tag = "outlinecaddy/missing-core-ancestor"
        self.tag(tag, source, annotated=True)

        result = self.run_scope(tag, source, base, core)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pinned Outline core replacement commit", result.stderr)
        self.assertIn("is not an ancestor", result.stderr)


if __name__ == "__main__":
    unittest.main()
