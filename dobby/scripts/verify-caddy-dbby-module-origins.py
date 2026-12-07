#!/usr/bin/env python3
"""Verify Caddy, original Outline requirement, and its effective fork origin."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from caddy_dbby_module_info import ModuleInfoError, verify_go_list_module
from caddy_dbby_sdk import graph_modules, verify_modules as verify_sdk_modules


def load_json_stream(raw: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    values: list[dict[str, Any]] = []
    offset = 0
    while offset < len(raw):
        while offset < len(raw) and raw[offset].isspace():
            offset += 1
        if offset >= len(raw):
            break
        value, offset = decoder.raw_decode(raw, offset)
        if not isinstance(value, dict):
            raise SystemExit("go mod download returned a non-object JSON value")
        values.append(value)
    return values


def pending(name: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SystemExit(f"caddy-dbby.lock.json is missing the finalized {name} pin")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--lockfile", type=Path, default=Path("caddy-dbby.lock.json"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    lock = json.loads(args.lockfile.read_text(encoding="utf-8"))
    source = lock["source"]
    caddy = lock["caddy"]
    replacement = source["outline_server_replacement"]
    module_dir = args.source_dir.resolve() / "outlinecaddy"
    if not (module_dir / "go.mod").is_file():
        raise SystemExit(f"Outline Caddy module not found: {module_dir}")

    original_module = source["outline_server_module"]
    original_version = source["outline_server_version"]
    replacement_module = replacement["module"]
    replacement_version = pending("Outline server replacement pseudo-version", replacement["version"])
    replacement_commit = pending("Outline server replacement commit", replacement["commit"])
    source_commit = pending("Outline Caddy source commit", source["commit"])
    if not re.fullmatch(r"[0-9a-f]{40}", replacement_commit):
        raise SystemExit("Outline server replacement commit must be a full lowercase Git SHA")
    if not replacement_version.endswith("-" + replacement_commit[:12]):
        raise SystemExit("Outline server replacement pseudo-version does not encode its pinned commit")
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise SystemExit("Outline Caddy source commit must be a full lowercase Git SHA")

    env = {**os.environ, "GOWORK": "off", "GOTOOLCHAIN": "local"}
    sdk_info = verify_sdk_modules(graph_modules(module_dir), lock)
    sdk = lock['sdk']['core_replacement']
    effective_module = json.loads(
        subprocess.check_output(
            ["go", "list", "-m", "-json", original_module],
            cwd=module_dir,
            env=env,
            text=True,
        )
    )
    try:
        verify_go_list_module(
            effective_module,
            module_path=original_module,
            module_version=original_version,
            replacement_path=replacement_module,
            replacement_version=replacement_version,
        )
    except ModuleInfoError as error:
        raise SystemExit(str(error)) from error

    requested = [
        ("github.com/caddyserver/caddy/v2", caddy["version"]),
        (original_module, original_version),
        (replacement_module, replacement_version),
        (sdk['module'], sdk['version']),
    ]
    with tempfile.TemporaryDirectory(prefix="outline-caddy-module-origins-") as temp_name:
        isolated_module = Path(temp_name)
        (isolated_module / "go.mod").write_text(
            "module verify.invalid/outline-caddy-modules\n\ngo 1.26.8\n",
            encoding="utf-8",
        )
        download_json = subprocess.check_output(
            ["go", "mod", "download", "-json", *(f"{path}@{version}" for path, version in requested)],
            cwd=isolated_module,
            env=env,
            text=True,
        )
    by_path = {record.get("Path"): record for record in load_json_stream(download_json)}

    expected = [
        {
            "role": "core_sdk_replacement",
            "path": sdk['module'], "version": sdk['version'],
            "origin": sdk['module_origin'], "commit": sdk['commit'],
            "ref": 'refs/tags/' + sdk['version'],
        },
        {
            "role": "caddy",
            "path": "github.com/caddyserver/caddy/v2",
            "version": caddy["version"],
            "origin": caddy["module_origin"],
            "commit": caddy["commit"],
            "ref": f"refs/tags/{caddy['version']}",
        },
        {
            "role": "original_requirement",
            "path": original_module,
            "version": original_version,
            "origin": source["outline_server_module_origin"],
            "commit": source["outline_server_commit"],
            "ref": None,
        },
        {
            "role": "effective_replacement",
            "path": replacement_module,
            "version": replacement_version,
            "origin": replacement["module_origin"],
            "commit": replacement_commit,
            "ref": None,
        },
    ]

    verified = []
    for pins in expected:
        record = by_path.get(pins["path"])
        if not record:
            raise SystemExit(f"go mod download did not resolve {pins['path']}")
        if record.get("Version") != pins["version"]:
            raise SystemExit(
                f"{pins['path']} resolved as {record.get('Version')!r}; expected {pins['version']!r}"
            )
        origin = record.get("Origin") or {}
        actual_origin = (origin.get("URL"), origin.get("Hash"), origin.get("Ref"))
        expected_origin = (pins["origin"], pins["commit"], pins["ref"])
        if actual_origin != expected_origin:
            raise SystemExit(
                f"{pins['path']} VCS origin is {actual_origin!r}; expected {expected_origin!r}"
            )
        verified.append(
            {
                "role": pins["role"],
                "path": pins["path"],
                "version": pins["version"],
                "origin": pins["origin"],
                "commit": pins["commit"],
                "ref": pins["ref"],
                "sum": record.get("Sum", ""),
                "go_mod_sum": record.get("GoModSum", ""),
            }
        )

    result = {
        "schema_version": 2,
        "outline_server_requirement": {
            "path": original_module,
            "version": original_version,
            "effective_replacement": {
                "path": replacement_module,
                "version": replacement_version,
                "commit": replacement_commit,
            },
        },
        "verified_modules": verified,
        "sdk": sdk_info,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for module in verified:
        print(
            f"verified_module={module['role']}:{module['path']}@"
            f"{module['version']}#{module['commit']}"
        )


if __name__ == "__main__":
    main()
