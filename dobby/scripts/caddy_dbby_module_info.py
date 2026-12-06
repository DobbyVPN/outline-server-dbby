#!/usr/bin/env python3
"""Parse and verify Go's resolved module replacement metadata."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


class ModuleInfoError(ValueError):
    """Raised when Go module metadata differs from the release pins."""


def _parse_replacement(record: dict[str, str], fields: list[str], index: int) -> None:
    if len(fields) < index + 3:
        raise ModuleInfoError("malformed replacement entry in go version -m output")
    if "replace_path" in record:
        raise ModuleInfoError(f"duplicate replacement metadata for {record['path']}")
    record["replace_path"] = fields[index + 1]
    record["replace_version"] = fields[index + 2]
    for value in fields[index + 3 :]:
        if value.startswith("h1:"):
            record["replace_sum"] = value


def parse_go_version_m(output: str) -> list[dict[str, str]]:
    """Parse `go version -m`, accepting inline and following-line replaces."""
    modules: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "dep":
            if len(fields) < 3:
                raise ModuleInfoError(f"malformed dependency line in go version -m: {line}")
            current = {"path": fields[1], "version": fields[2]}
            modules.append(current)
            for index, field in enumerate(fields[3:], start=3):
                if field.startswith("h1:"):
                    current["sum"] = field
                elif field == "=>":
                    _parse_replacement(current, fields, index)
                    break
        elif fields[0] == "=>":
            if current is None:
                raise ModuleInfoError("replacement metadata has no preceding dependency")
            _parse_replacement(current, fields, 0)
            current = None
        else:
            current = None
    if not modules:
        raise ModuleInfoError("go version -m returned no dependency records")
    return sorted(modules, key=lambda module: module["path"])


def require_module_replacement(
    modules: list[dict[str, str]],
    *,
    module_path: str,
    module_version: str,
    replacement_path: str,
    replacement_version: str,
) -> dict[str, str]:
    matches = [module for module in modules if module.get("path") == module_path]
    if len(matches) != 1:
        raise ModuleInfoError(
            f"binary has {len(matches)} dependency records for {module_path}; expected exactly one"
        )
    module = matches[0]
    if module.get("version") != module_version:
        raise ModuleInfoError(
            f"binary requirement {module_path} is {module.get('version')!r}; "
            f"expected {module_version!r}"
        )
    actual = (module.get("replace_path"), module.get("replace_version"))
    expected = (replacement_path, replacement_version)
    if actual != expected:
        raise ModuleInfoError(
            f"binary replacement for {module_path}@{module_version} is {actual!r}; "
            f"expected {expected!r}"
        )
    return module


def verify_go_list_module(
    record: dict[str, Any],
    *,
    module_path: str,
    module_version: str,
    replacement_path: str,
    replacement_version: str,
) -> dict[str, Any]:
    if record.get("Path") != module_path:
        raise ModuleInfoError(
            f"go list module is {record.get('Path')!r}; expected {module_path!r}"
        )
    if record.get("Version") != module_version:
        raise ModuleInfoError(
            f"go list requirement {module_path} is {record.get('Version')!r}; "
            f"expected {module_version!r}"
        )
    replacement = record.get("Replace")
    if not isinstance(replacement, dict):
        raise ModuleInfoError(f"go list has no effective replacement for {module_path}")
    actual = (replacement.get("Path"), replacement.get("Version"))
    expected = (replacement_path, replacement_version)
    if actual != expected:
        raise ModuleInfoError(
            f"go list replacement for {module_path}@{module_version} is {actual!r}; "
            f"expected {expected!r}"
        )
    return replacement


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=("build-info", "go-list-json"), required=True)
    parser.add_argument("--input", type=Path, default=Path("-"))
    parser.add_argument("--module", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--replacement-module", required=True)
    parser.add_argument("--replacement-version", required=True)
    args = parser.parse_args()

    raw = sys.stdin.read() if str(args.input) == "-" else args.input.read_text(encoding="utf-8")
    try:
        if args.format == "build-info":
            record = require_module_replacement(
                parse_go_version_m(raw),
                module_path=args.module,
                module_version=args.version,
                replacement_path=args.replacement_module,
                replacement_version=args.replacement_version,
            )
        else:
            record = verify_go_list_module(
                json.loads(raw),
                module_path=args.module,
                module_version=args.version,
                replacement_path=args.replacement_module,
                replacement_version=args.replacement_version,
            )
    except (json.JSONDecodeError, ModuleInfoError) as error:
        raise SystemExit(str(error)) from error
    print(f"verified_requirement={args.module}@{args.version}")
    print(f"verified_replacement={args.replacement_module}@{args.replacement_version}")


if __name__ == "__main__":
    main()
