from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from caddy_dbby_module_info import (  # noqa: E402
    ModuleInfoError,
    parse_go_version_m,
    require_module_replacement,
    verify_go_list_module,
)


ORIGINAL_MODULE = "golang.getoutline.org/tunnel-server"
ORIGINAL_VERSION = "v1.9.3-rc2.0.20260904072137-2e9909e67173"
FORK_MODULE = "github.com/DobbyVPN/outliner-tunnel-server-fork"
FORK_VERSION = "test-replacement-version"


class GoModuleReplacementMetadataTest(unittest.TestCase):
    def _require(self, output: str) -> dict[str, str]:
        return require_module_replacement(
            parse_go_version_m(output),
            module_path=ORIGINAL_MODULE,
            module_version=ORIGINAL_VERSION,
            replacement_path=FORK_MODULE,
            replacement_version=FORK_VERSION,
        )

    def test_parses_multiline_go_version_replacement(self) -> None:
        output = f"""path example.org/caddy
mod example.org/caddy (devel)
dep {ORIGINAL_MODULE} {ORIGINAL_VERSION} h1:originalsum
=> {FORK_MODULE} {FORK_VERSION}
dep github.com/caddyserver/caddy/v2 v2.11.7 h1:caddysum
"""
        record = self._require(output)
        self.assertEqual(record["path"], ORIGINAL_MODULE)
        self.assertEqual(record["version"], ORIGINAL_VERSION)
        self.assertEqual(record["replace_path"], FORK_MODULE)
        self.assertEqual(record["replace_version"], FORK_VERSION)
        self.assertEqual(record["sum"], "h1:originalsum")

    def test_parses_inline_go_version_replacement(self) -> None:
        output = (
            f"dep {ORIGINAL_MODULE} {ORIGINAL_VERSION} => {FORK_MODULE} "
            f"{FORK_VERSION} h1:forksum\n"
        )
        record = self._require(output)
        self.assertEqual(record["replace_path"], FORK_MODULE)
        self.assertEqual(record["replace_version"], FORK_VERSION)
        self.assertEqual(record["replace_sum"], "h1:forksum")

    def test_missing_replacement_fails(self) -> None:
        with self.assertRaisesRegex(ModuleInfoError, "replacement for"):
            self._require(f"dep {ORIGINAL_MODULE} {ORIGINAL_VERSION}\n")

    def test_wrong_replacement_module_fails(self) -> None:
        output = f"dep {ORIGINAL_MODULE} {ORIGINAL_VERSION}\n=> example.org/fork {FORK_VERSION}\n"
        with self.assertRaisesRegex(ModuleInfoError, "replacement for"):
            self._require(output)

    def test_wrong_replacement_version_fails(self) -> None:
        output = f"dep {ORIGINAL_MODULE} {ORIGINAL_VERSION} => {FORK_MODULE} wrong-replacement-version\n"
        with self.assertRaisesRegex(ModuleInfoError, "replacement for"):
            self._require(output)

    def test_wrong_original_requirement_version_fails(self) -> None:
        output = f"dep {ORIGINAL_MODULE} v1.9.3-rc2 => {FORK_MODULE} {FORK_VERSION}\n"
        with self.assertRaisesRegex(ModuleInfoError, "requirement"):
            self._require(output)

    def test_go_list_requires_the_effective_replacement(self) -> None:
        record = {
            "Path": ORIGINAL_MODULE,
            "Version": ORIGINAL_VERSION,
            "Replace": {"Path": FORK_MODULE, "Version": FORK_VERSION},
        }
        replacement = verify_go_list_module(
            record,
            module_path=ORIGINAL_MODULE,
            module_version=ORIGINAL_VERSION,
            replacement_path=FORK_MODULE,
            replacement_version=FORK_VERSION,
        )
        self.assertEqual(replacement["Path"], FORK_MODULE)

    def test_go_list_missing_or_wrong_replacement_fails(self) -> None:
        arguments = {
            "module_path": ORIGINAL_MODULE,
            "module_version": ORIGINAL_VERSION,
            "replacement_path": FORK_MODULE,
            "replacement_version": FORK_VERSION,
        }
        for replacement in (
            None,
            {"Path": FORK_MODULE, "Version": "wrong-replacement-version"},
            {"Path": "example.org/fork", "Version": FORK_VERSION},
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ModuleInfoError):
                verify_go_list_module(
                    {"Path": ORIGINAL_MODULE, "Version": ORIGINAL_VERSION, "Replace": replacement},
                    **arguments,
                )


if __name__ == "__main__":
    unittest.main()
