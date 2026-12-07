#!/usr/bin/env python3
"""Verify that the release source contains only the extension and pinned core fix."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


FROZEN_CORE_PATHS = (
    "service/udp.go",
    "service/udp_linux.go",
    "service/udp_other.go",
    "service/udp_test.go",
)


class SourceScopeError(ValueError):
    """Raised when source ancestry, changed paths, or frozen core blobs differ."""


def _git(repository: Path, *arguments: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", os.fspath(repository), *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        detail = os.fsdecode(result.stderr).strip()
        command = " ".join(arguments)
        raise SourceScopeError(f"git {command} failed: {detail}")
    return result.stdout


def _commit(repository: Path, revision: str, label: str) -> str:
    value = _git(repository, "rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise SourceScopeError(f"{label} did not resolve to a full Git commit SHA")
    return value


def _require_ancestor(repository: Path, ancestor: str, descendant: str, label: str) -> None:
    result = subprocess.run(
        ["git", "-C", os.fspath(repository), "merge-base", "--is-ancestor", ancestor, descendant],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode == 1:
        raise SourceScopeError(f"pinned {label} commit {ancestor} is not an ancestor of source {descendant}")
    if result.returncode:
        detail = os.fsdecode(result.stderr).strip()
        raise SourceScopeError(f"could not verify {label} ancestry: {detail}")


def _blob(repository: Path, revision: str, path: str) -> str:
    spec = f"{revision}:{path}"
    value = _git(repository, "rev-parse", "--verify", spec).decode().strip()
    object_type = _git(repository, "cat-file", "-t", value).decode().strip()
    if object_type != "blob":
        raise SourceScopeError(f"frozen core path {path} is not a file at {revision}")
    return value


def verify_source_scope(
    repository: Path,
    *,
    source_tag: str,
    source_commit: str,
    upstream_base_commit: str,
    core_commit: str,
) -> dict[str, Any]:
    """Check ancestry, the final diff allowlist, and core-file tree identity."""
    repository = repository.resolve()
    pins = (
        ("source", source_commit),
        ("upstream base", upstream_base_commit),
        ("Outline core replacement", core_commit),
    )
    for label, value in pins:
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise SourceScopeError(f"pinned {label} commit must be a full lowercase Git SHA")

    resolved_source = _commit(repository, source_commit, "source commit")
    if resolved_source != source_commit:
        raise SourceScopeError(f"source commit resolved as {resolved_source}; expected {source_commit}")
    resolved_tag = _commit(repository, source_tag if re.fullmatch(r"[0-9a-f]{40}", source_tag) else f"refs/tags/{source_tag}", "source reference")
    if resolved_tag != source_commit:
        raise SourceScopeError(
            f"source tag {source_tag} resolves to {resolved_tag}; expected {source_commit}"
        )

    _commit(repository, upstream_base_commit, "upstream base commit")
    _commit(repository, core_commit, "Outline core replacement commit")
    _require_ancestor(repository, upstream_base_commit, source_commit, "upstream base")
    _require_ancestor(repository, core_commit, source_commit, "Outline core replacement")

    raw_paths = _git(
        repository,
        "diff",
        "--name-only",
        "-z",
        f"{upstream_base_commit}...{source_commit}",
    )
    changed_paths = [os.fsdecode(path) for path in raw_paths.split(b"\0") if path]
    if not changed_paths:
        raise SourceScopeError("source tag contains no changes from the pinned upstream base")

    frozen_core_paths = set(FROZEN_CORE_PATHS)
    disallowed = [
        path
        for path in changed_paths
        if not path.startswith(("outlinecaddy/", "dobby/", ".github/workflows/")) and path not in (".gitignore", "go.mod", "go.sum") and path not in frozen_core_paths
    ]
    if disallowed:
        raise SourceScopeError("changes escape the allowed source paths: " + ", ".join(disallowed))

    frozen_blobs: dict[str, str] = {}
    for path in FROZEN_CORE_PATHS:
        core_blob = _blob(repository, core_commit, path)
        source_blob = _blob(repository, source_commit, path)
        if source_blob != core_blob:
            raise SourceScopeError(
                f"frozen core file {path} drifted after replacement commit {core_commit}: "
                f"source blob {source_blob} != core blob {core_blob}"
            )
        frozen_blobs[path] = source_blob

    return {
        "source_commit": source_commit,
        "source_tag": source_tag,
        "upstream_base_commit": upstream_base_commit,
        "core_commit": core_commit,
        "changed_paths": changed_paths,
        "frozen_core_blobs": frozen_blobs,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--source-tag", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--upstream-base-commit", required=True)
    parser.add_argument("--core-commit", required=True)
    args = parser.parse_args()

    try:
        result = verify_source_scope(
            args.source_dir,
            source_tag=args.source_tag,
            source_commit=args.source_commit,
            upstream_base_commit=args.upstream_base_commit,
            core_commit=args.core_commit,
        )
    except SourceScopeError as error:
        raise SystemExit(str(error)) from error
    print(f"source_commit={result['source_commit']}")
    print(f"source_tag={result['source_tag']}")
    print(f"source_changed_paths={len(result['changed_paths'])}")
    print(f"frozen_core_commit={result['core_commit']}")
    for path, blob in result["frozen_core_blobs"].items():
        print(f"frozen_core_blob={path}:{blob}")


if __name__ == "__main__":
    main()
