#!/usr/bin/env python3
"""One locked environment and reviewed OCI identity for legacy-compatible artifacts."""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

LOCK = Path('caddy-dbby.lock.json')


def load_environment():
    lock = json.loads(LOCK.read_text())
    source, caddy, toolchain, release = (lock[key] for key in ('source', 'caddy', 'go', 'release'))
    replacement = source['outline_server_replacement']
    sdk = lock['sdk']['core_replacement']
    if sdk['module'] != 'github.com/DobbyVPN/outline-sdk-dbby' or sdk['module_origin'] != 'https://github.com/DobbyVPN/outline-sdk-dbby':
        raise RuntimeError('Core SDK must resolve from the accepted Dobby SDK repository')
    if not re.fullmatch(r'[0-9a-f]{40}', sdk['commit']):
        raise RuntimeError('Core SDK must pin its exact release commit')
    sha = source['commit']
    epoch = subprocess.check_output(['git', 'show', '-s', '--format=%ct', sha], text=True).strip()
    wrapper = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    subprocess.run(['git', 'merge-base', '--is-ancestor', sha, wrapper], check=True)
    subprocess.run(['git', 'merge-base', '--is-ancestor', replacement['commit'], sha], check=True)
    owned = [':/', ':(top,exclude)dobby', ':(top,exclude).github', ':(top,exclude).gitignore']
    changed = subprocess.check_output(['git', 'diff', '--name-only', sha, wrapper, '--', *owned], text=True).strip()
    if changed:
        raise RuntimeError('Source files changed after pinned source commit: ' + changed)
    core_paths = [*owned, ':(top,exclude)outlinecaddy']
    changed = subprocess.check_output(['git', 'diff', '--name-only', replacement['commit'], sha, '--', *core_paths], text=True).strip()
    if changed:
        raise RuntimeError('Core files changed after pinned compiled-core commit: ' + changed)
    values = {
        'SOURCE_REPOSITORY': source['repository'], 'SOURCE_TAG': source['tag'], 'SOURCE_SHA': sha,
        'SOURCE_DATE_EPOCH': epoch,
        'SOURCE_DATE': dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'UPSTREAM_BASE_REPOSITORY': source['upstream_base_repository'],
        'UPSTREAM_BASE_SHA': source['upstream_base_commit'],
        'OUTLINE_SERVER_MODULE': source['outline_server_module'],
        'OUTLINE_SERVER_MODULE_ORIGIN': source['outline_server_module_origin'],
        'OUTLINE_SERVER_VERSION': source['outline_server_version'],
        'OUTLINE_SERVER_SHA': source['outline_server_commit'],
        'OUTLINE_SERVER_REPLACEMENT_MODULE': replacement['module'],
        'OUTLINE_SERVER_REPLACEMENT_MODULE_ORIGIN': replacement['module_origin'],
        'OUTLINE_SERVER_REPLACEMENT_VERSION': replacement['version'],
        'OUTLINE_SERVER_REPLACEMENT_SHA': replacement['commit'],
        'CADDY_VERSION': caddy['version'], 'CADDY_SHA': caddy['commit'],
        'CADDY_MODULE_ORIGIN': caddy['module_origin'], 'CADDY_RUNTIME_IMAGE': caddy['runtime_image'],
        'GO_VERSION': toolchain['version'], 'GO_BUILDER_IMAGE': toolchain['builder_image'],
        'BINARY_VERSION': release['binary_version'], 'IMAGE_VERSION': release['binary_version'],
        'RELEASE_TAG': release['release_tag'], 'IMAGE_REPOSITORY': release['image_repository'],
        'IMAGE_TAG': release['image_tag'], 'MOVING_IMAGE_TAG': release['moving_image_tag'],
        'WRAPPER_REPOSITORY': lock['repository'], 'WRAPPER_SHA': wrapper,
        'OUTLINE_SDK_VERSION': lock['sdk']['core'], 'OUTLINE_SDK_X_VERSION': lock['sdk']['x'],
        'EXPECTED_GO_VERSION': toolchain['version'], 'EXPECTED_CADDY_VERSION': caddy['version'],
        'BUILD_SCRIPT_PATH': str(Path('scripts/build-caddy-dbby.sh').resolve()),
        'SOURCE_SCOPE_SCRIPT_PATH': str(Path('scripts/verify-caddy-dbby-source-scope.py').resolve()),
        'DOCKERFILE_PATH': str(Path('Dockerfile.caddy').resolve()), 'LOCKFILE_PATH': str(LOCK.resolve()),
        'ARCHIVE': 'caddy_' + release['binary_version'].removeprefix('v') + '_linux_amd64.tar.gz',
    }
    if values['SOURCE_REPOSITORY'] != lock['repository'] or values['WRAPPER_REPOSITORY'] != lock['repository']:
        raise RuntimeError('Source and build owner must be canonical repository')
    if replacement['module'] != 'github.com/' + lock['repository']:
        raise RuntimeError('Compiled core must resolve from canonical source repository')
    for key, value in values.items():
        if not isinstance(value, str) or not value or '\n' in value or '\r' in value:
            raise RuntimeError('Invalid locked build field: ' + key)
    if not replacement['version'].endswith('-' + replacement['commit'][:12]):
        raise RuntimeError('Compiled core pseudo-version does not encode pinned commit')
    with open(os.environ['GITHUB_ENV'], 'a', encoding='utf-8') as target:
        for key, value in values.items():
            target.write(f'{key}={value}\n')
    if 'GITHUB_OUTPUT' in os.environ:
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as target:
            target.write(f'go_version={toolchain["version"]}\nsource_sha={sha}\n')
    print(json.dumps({key: values[key] for key in ['SOURCE_SHA', 'WRAPPER_SHA', 'GO_VERSION', 'BINARY_VERSION', 'CADDY_VERSION']}))


def oci_index(archive, output):
    with tarfile.open(archive, 'r:*') as image:
        index_bytes = image.extractfile('index.json').read()
        for _ in range(4):
            index = json.loads(index_bytes)
            if any(item.get('platform') for item in index.get('manifests', [])):
                break
            nested = index.get('manifests', [])
            if len(nested) != 1:
                raise RuntimeError('Expected exactly one nested OCI index')
            digest = nested[0]['digest']
            if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
                raise RuntimeError('Invalid OCI descriptor')
            index_bytes = image.extractfile('blobs/sha256/' + digest[7:]).read()
            if 'sha256:' + hashlib.sha256(index_bytes).hexdigest() != digest:
                raise RuntimeError('OCI index digest mismatch')
        else:
            raise RuntimeError('Unexpected OCI nesting depth')
    output.write_bytes(index_bytes)
    digest = 'sha256:' + hashlib.sha256(index_bytes).hexdigest()
    return digest


def verify_review():
    info = json.loads(Path('out/build-info.json').read_text())
    lock = json.loads(LOCK.read_text())
    checks = [(Path('out/caddy'), info['binary']['sha256']),
              (Path('out') / info['archive']['name'], info['archive']['sha256']),
              (Path('out/outline-caddy.oci.tar'), info['preview_oci_archive']['sha256'])]
    for path, expected in checks:
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else hashlib.sha256(stream.read()).hexdigest()
        if digest != expected:
            raise RuntimeError('Reviewed artifact digest differs: ' + str(path))
    with tarfile.open(Path('out') / info['archive']['name'], 'r:gz') as archive:
        members=archive.getmembers()
        if [m.name for m in members] != ['LICENSE','caddy'] or not all(m.isfile() for m in members):
            raise RuntimeError('Native archive layout differs from the legacy contract')
        if hashlib.sha256(archive.extractfile('caddy').read()).hexdigest() != info['binary']['sha256']:
            raise RuntimeError('Archived executable differs from reviewed binary')
    if info['source']['commit'] != lock['source']['commit'] or info['wrapper']['commit'] != os.environ['WRAPPER_SHA']:
        raise RuntimeError('Review source/recipe differs from the accepted lock')
    if info['wrapper']['recipe_sha256'] != hashlib.sha256(LOCK.read_bytes()).hexdigest():
        raise RuntimeError('Review lock digest differs')
    if (info['version'], info['release_tag']) != (lock['release']['binary_version'], lock['release']['release_tag']):
        raise RuntimeError('Review release identity differs')
    digest = oci_index(Path('out/outline-caddy.oci.tar'), Path('out/preview-image-index.json'))
    if digest != info['image']['preview_oci_index_digest']:
        raise RuntimeError('Reviewed OCI index differs')
    print('Reviewed native/OCI/source/lock identities verified.')


if __name__ == '__main__':
    if sys.argv[1] == 'env':
        load_environment()
    elif sys.argv[1] == 'oci-index':
        print(oci_index(Path('out/outline-caddy.oci.tar'), Path('out/preview-image-index.json')))
    elif sys.argv[1] == 'verify-review':
        verify_review()
    elif sys.argv[1] == 'verify-public':
        # Never use the job token or Docker credentials for this acceptance gate.
        image=os.environ['IMAGE_REPOSITORY'].removeprefix('ghcr.io/')
        with urllib.request.urlopen('https://ghcr.io/token?service=ghcr.io&scope=repository:'+image+':pull',timeout=30) as response:
            token=json.load(response)['token']
        request=urllib.request.Request('https://ghcr.io/v2/'+image+'/manifests/'+os.environ['IMAGE_TAG'],headers={
            'Authorization':'Bearer '+token,'Accept':'application/vnd.oci.image.index.v1+json'})
        with urllib.request.urlopen(request,timeout=30) as response:
            raw=response.read()
        if 'sha256:'+hashlib.sha256(raw).hexdigest()!=sys.argv[2]:
            raise RuntimeError('Anonymous image index differs from reviewed image')
        print('Anonymous image pull/index access verified.')
    else:
        raise SystemExit('Unknown release command')
