#!/usr/bin/env python3
"""Verify the selected core SDK fork and stock transport module identities."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from caddy_dbby_module_info import parse_go_version_m, require_module_replacement

CORE = 'golang.getoutline.org/sdk'
TRANSPORTS = {'x': CORE + '/x', 'quic': 'github.com/quic-go/quic-go', 'qpack': 'github.com/quic-go/qpack'}


def verify_modules(modules, lock):
    sdk = lock['sdk']
    replacement = sdk['core_replacement']
    require_module_replacement(modules, module_path=CORE, module_version=sdk['core'],
        replacement_path=replacement['module'], replacement_version=replacement['version'])
    for field, path in TRANSPORTS.items():
        matches = [m for m in modules if m.get('path') == path]
        if len(matches) != 1 or matches[0].get('version') != sdk[field]:
            raise ValueError('SDK transport version differs: ' + path)
        if matches[0].get('replace_path'):
            raise ValueError('Unexpected transport replacement: ' + path)
    return {'core': {'module': CORE, 'version': sdk['core'], 'effective_replacement': replacement},
            **{name: sdk[name] for name in TRANSPORTS}}


def graph_modules(directory):
    modules = []
    for path in [CORE, *TRANSPORTS.values()]:
        info = json.loads(subprocess.check_output(['go', '-C', str(directory), 'list', '-mod=readonly', '-m', '-json', path], text=True))
        item = {'path': info['Path'], 'version': info['Version']}
        if info.get('Replace'):
            item.update(replace_path=info['Replace']['Path'], replace_version=info['Replace'].get('Version', ''))
        modules.append(item)
    return modules


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--lockfile', required=True, type=Path)
    parser.add_argument('--module-dir', type=Path)
    args = parser.parse_args()
    modules = graph_modules(args.module_dir) if args.module_dir else parse_go_version_m(sys.stdin.read())
    print(json.dumps(verify_modules(modules, json.loads(args.lockfile.read_text())), sort_keys=True))
