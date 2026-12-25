#!/usr/bin/env python3
"""Follow stable Caddy, Outline master and published Dobby core SDK releases."""
import base64
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LOCK = Path('dobby/caddy-dbby.lock.json')
REQUIRED_JOB = 'Core and extension verification'
ACTIONS_APP_ID = 15368
WORKFLOW = '/actions/workflows/upstream.yml'
OUTLINE = 'OutlineFoundation/tunnel-server'
CADDY = 'caddyserver/caddy'
SDK = 'DobbyVPN/outline-sdk-dbby'


def git(*args, data=None, env=None):
    return subprocess.check_output(['git', *args], input=data, text=True, env=env).strip()


def _api_error_detail(error):
    try:
        raw = error.read(4096)
    except OSError:
        return ''
    finally:
        try:
            error.close()
        except OSError:
            pass
    try:
        payload = json.loads(raw.decode('utf-8', errors='replace')) if raw else None
    except ValueError:
        return ''
    if not isinstance(payload, dict):
        return ''
    parts = []
    if isinstance(payload.get('message'), str) and payload['message'].strip():
        parts.append(payload['message'].strip())
    if isinstance(payload.get('errors'), list):
        for item in payload['errors'][:5]:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get('message'), str) and item['message'].strip():
                parts.append(item['message'].strip())
    detail = '; '.join(dict.fromkeys(' '.join(p.split()) for p in parts))
    return f': {detail[:300]}' if detail else ''


def api(method, path, body=None, missing=False, repository=None):
    url = 'https://api.github.com/repos/' + (repository or os.environ['GITHUB_REPOSITORY']) + path
    request = urllib.request.Request(url, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                 'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json',
                 'User-Agent': 'outline-server-dbby-updater'})
    if path == '/actions/workflows/test.yml/dispatches':
        # This API version returns the dispatched run ID rather than an empty 204.
        request.add_header('X-GitHub-Api-Version', '2026-03-10')
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        if missing and error.code == 404:
            error.close()
            return None
        detail = _api_error_detail(error)
        raise RuntimeError(f'GitHub {method} {path}: HTTP {error.code}{detail}') from None


def stable_version(tag, prefix=''):
    match = re.fullmatch(re.escape(prefix) + r'v(\d+)\.(\d+)\.(\d+)', tag)
    return tuple(map(int, match.groups())) if match else None


def published_releases(repository):
    result, page = [], 1
    while True:
        batch = api('GET', f'/releases?per_page=100&page={page}', repository=repository)
        result.extend(r for r in batch if not r['draft'] and not r['prerelease'] and r.get('published_at'))
        if len(batch) < 100:
            return result
        page += 1


def latest_stable(releases, prefix=''):
    tags = [r['tag_name'] for r in releases if stable_version(r['tag_name'], prefix) is not None]
    if not tags:
        raise RuntimeError(f'No published stable releases for {prefix or "server"}')
    return max(tags, key=lambda tag: stable_version(tag, prefix))


def sdk_version(tag):
    match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)-dbby\.(\d+)', tag)
    return tuple(map(int, match.groups())) if match else None


def latest_sdk(releases):
    tags = [r['tag_name'] for r in releases if sdk_version(r['tag_name']) is not None]
    if not tags:
        raise RuntimeError('No published stable Dobby core SDK release')
    return max(tags, key=sdk_version)


def apply_sdk_pin(lock, directory):
    """The consuming module owns replacements; dependency replaces do not propagate."""
    sdk = lock['sdk']; replacement = sdk['core_replacement']
    subprocess.run(['go', '-C', str(directory), 'mod', 'edit',
        '-require=golang.getoutline.org/sdk@' + sdk['core'],
        '-replace=golang.getoutline.org/sdk=' + replacement['module'] + '@' + replacement['version']], check=True)


def record_sdk_graph(lock):
    """Keep the chosen core fork while following upstream stock transport inputs."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'scripts'))
    from caddy_dbby_sdk import graph_modules, verify_modules, TRANSPORTS
    modules = graph_modules('outlinecaddy')
    for field, path in TRANSPORTS.items():
        lock['sdk'][field] = next(m['version'] for m in modules if m['path'] == path)
    verify_modules(modules, lock)


def ancestor(old, new):
    result = subprocess.run(['git', 'merge-base', '--is-ancestor', old, new], capture_output=True)
    if result.returncode not in (0, 1):
        raise RuntimeError('Cannot establish upstream ancestry')
    return result.returncode == 0


def release_identity(old, caddy):
    prefix = caddy + '-r3-dbby.'
    previous = old['binary_version']
    serial = int(previous[len(prefix):]) + 1 if previous.startswith(prefix) else 1
    version = prefix + str(serial)
    return {'binary_version': version, 'release_tag': 'caddy-' + version, 'image_tag': version}


def outputs(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as target:
        for key, value in values.items():
            if '\n' in str(value) or '\r' in str(value):
                raise RuntimeError('Invalid workflow output')
            target.write(f'{key}={value}\n')
    print(json.dumps(values))


def guard(lock):
    if os.environ.get('GITHUB_REPOSITORY') != lock['repository']:
        raise RuntimeError('Unexpected repository')
    if os.environ.get('GITHUB_REF') != 'refs/heads/main':
        raise RuntimeError('Updater/publication requires canonical main')
    if os.environ.get('GITHUB_EVENT_NAME') not in ('schedule', 'workflow_dispatch'):
        raise RuntimeError('Updater/publication requires schedule or workflow_dispatch')


def push(branch):
    auth = base64.b64encode(('x-access-token:' + os.environ['GH_TOKEN']).encode()).decode()
    git('push', 'origin', 'HEAD:refs/heads/' + branch, env={**os.environ,
        'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.https://github.com/.extraheader',
        'GIT_CONFIG_VALUE_0': 'AUTHORIZATION: basic ' + auth})


def commit(message):
    git('add', '--all')
    parent_dates = []
    for revision in ('HEAD', 'MERGE_HEAD'):
        result = subprocess.run(['git', 'show', '-s', '--format=%ct', revision], text=True, capture_output=True)
        if result.returncode == 0:
            parent_dates.extend(int(value) for value in result.stdout.splitlines())
    epoch = max(parent_dates or [1700000000]) + 1
    date = str(epoch) + ' +0000'
    git('commit', '-m', message, env={**os.environ, 'GIT_AUTHOR_DATE': date, 'GIT_COMMITTER_DATE': date})
    return git('rev-parse', 'HEAD')


def fetch_tag(repository, tag, namespace):
    ref = f'refs/upstream/{namespace}/{tag}'
    git('fetch', '--no-tags', 'https://github.com/' + repository + '.git',
        '+refs/tags/' + tag + ':' + ref)
    return git('rev-parse', ref + '^{commit}')


def apply_outline_delta(old, new):
    paths = ['.', ':(top,exclude).github', ':(top,exclude)dobby']
    patch = subprocess.check_output(['git', 'diff', '--binary', old, new, '--', *paths])
    git('merge', '--strategy=ours', '--no-commit', '--no-ff', new)
    if patch:
        subprocess.run(['git', 'apply', '--3way', '--index'], input=patch, check=True)
    commit(f'chore(upstream): integrate Outline master {new[:12]}')


def raw(repository, revision, path):
    url = f'https://raw.githubusercontent.com/{repository}/{revision}/{path}'
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read().decode()


def go_tuple(version):
    parts = tuple(map(int, version.removeprefix('go').split('.')))
    return parts + (0,) * (3 - len(parts))


def go_minimum(manifest):
    minimum = re.search(r'^go ([\d.]+)$', manifest, re.M)
    if not minimum:
        raise RuntimeError('Missing upstream Go minimum')
    versions = [minimum.group(1)]
    toolchain = re.search(r'^toolchain go([\d.]+)$', manifest, re.M)
    if toolchain:
        versions.append(toolchain.group(1))
    return max(versions, key=go_tuple)


def select_go(current, minimum):
    if go_tuple(current) >= go_tuple(minimum):
        return current
    with urllib.request.urlopen('https://go.dev/dl/?mode=json&include=all', timeout=30) as response:
        releases = json.load(response)
    family = go_tuple(minimum)[:2]
    versions = [r['version'].removeprefix('go') for r in releases
                if r.get('stable') and re.fullmatch(r'go\d+\.\d+\.\d+', r['version'])
                and go_tuple(r['version'])[:2] == family and go_tuple(r['version']) >= go_tuple(minimum)]
    if not versions:
        raise RuntimeError('No published stable Go toolchain satisfies the candidate')
    return max(versions, key=go_tuple)


def image_digest(repository, tag):
    token_url = 'https://auth.docker.io/token?' + urllib.parse.urlencode({
        'service': 'registry.docker.io', 'scope': f'repository:{repository}:pull'})
    with urllib.request.urlopen(token_url, timeout=30) as response:
        token = json.load(response)['token']
    request = urllib.request.Request(f'https://registry-1.docker.io/v2/{repository}/manifests/{tag}',
        method='HEAD', headers={'Authorization': 'Bearer ' + token,
        'Accept': 'application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        digest = response.headers.get('Docker-Content-Digest', '')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise RuntimeError('Registry did not return a pinned image digest')
    return digest


def resolve_changes(lock, caddy_releases, sdk_releases):
    changes = {}
    caddy_tag = latest_stable(caddy_releases)
    if stable_version(caddy_tag) > stable_version(lock['caddy']['version']):
        changes['caddy'] = (caddy_tag, fetch_tag(CADDY, caddy_tag, 'caddy'))
    sdk_tag = latest_sdk(sdk_releases)
    if sdk_version(sdk_tag) > sdk_version(lock['sdk']['core_replacement']['version']):
        changes['sdk'] = (sdk_tag, fetch_tag(SDK, sdk_tag, 'sdk'))
    upstream = lock['upstream']
    remote = git('ls-remote', '--exit-code',
        'https://github.com/' + upstream['repository'] + '.git',
        'refs/heads/' + upstream['branch'])
    revision = remote.split()[0]
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise RuntimeError('Invalid Outline master revision')
    if revision != upstream['commit']:
        git('fetch', '--no-tags', 'https://github.com/' + upstream['repository'] + '.git', revision)
        if not ancestor(upstream['commit'], revision):
            raise RuntimeError('Outline master rewrote accepted ancestry; automatic update held')
        changes['outline'] = revision
    return changes


def prepare():
    lock = json.loads(LOCK.read_text())
    guard(lock)
    api('PUT', WORKFLOW + '/enable')
    if git('status', '--porcelain'):
        raise RuntimeError('Update checkout is dirty')
    base = git('rev-parse', 'HEAD')
    accepted_caddy = fetch_tag(CADDY, lock['caddy']['version'], 'caddy')
    if accepted_caddy != lock['caddy']['commit']:
        raise RuntimeError('Previously accepted Caddy tag moved')
    sdk = lock['sdk']['core_replacement']
    if fetch_tag(SDK, sdk['version'], 'sdk') != sdk['commit']:
        raise RuntimeError('Previously accepted core SDK release tag moved')
    changes = resolve_changes(lock, published_releases(CADDY), published_releases(SDK))
    if not changes:
        tag = urllib.parse.quote(lock['release']['release_tag'], safe='')
        release = api('GET', '/releases/tags/' + tag, missing=True)
        mode = 'release' if release is None or release.get('draft') else 'none'
        outputs(mode=mode, base=base, revision=base)
        return
    git('config', 'user.name', 'github-actions[bot]')
    git('config', 'user.email', '41898282+github-actions[bot]@users.noreply.github.com')
    outline_changed = 'outline' in changes
    if outline_changed:
        revision = changes['outline']
        apply_outline_delta(lock['upstream']['commit'], revision)
        lock['upstream']['commit'] = revision
        lock['source']['upstream_base_commit'] = revision
        lock['source']['outline_server_commit'] = revision
        original = json.loads(subprocess.check_output([
            'go', 'list', '-m', '-json', 'golang.getoutline.org/tunnel-server@' + revision],
            text=True, env={**os.environ, 'GOWORK': 'off', 'GOTOOLCHAIN': 'auto'}))
        lock['source']['outline_server_version'] = original['Version']
    if 'sdk' in changes:
        tag, revision = changes['sdk']
        lock['sdk']['core'] = tag.rsplit('-dbby.', 1)[0]
        lock['sdk']['core_replacement'].update(version=tag, commit=revision)
    replacement = lock['source']['outline_server_replacement']
    env = {**os.environ, 'GOWORK': 'off', 'GOTOOLCHAIN': 'auto'}
    apply_sdk_pin(lock, '.')
    apply_sdk_pin(lock, 'outlinecaddy')
    if outline_changed or 'sdk' in changes:
        subprocess.run(['go', 'mod', 'tidy'], check=True, env=env)
        # Pin the complete root graph before exposing a resolvable core commit.
        if git('status', '--porcelain'):
            commit('chore(core): retain selected Dobby SDK release')
        core = git('rev-parse', 'HEAD')
        push('automation/core-' + core[:20])
        info = json.loads(subprocess.check_output([
            'go', 'list', '-m', '-json', 'github.com/' + lock['repository'] + '@' + core],
            text=True, env=env))
        replacement.update(commit=core, version=info['Version'])
    if 'caddy' in changes:
        tag, revision = changes['caddy']
        lock['caddy'].update(version=tag, commit=revision)
        runtime_tag = tag.removeprefix('v') + '-alpine'
        lock['caddy']['runtime_image'] = 'caddy:' + runtime_tag + '@' + image_digest('library/caddy', runtime_tag)
    minimum = max([go_minimum(Path('go.mod').read_text()),
        go_minimum(Path('outlinecaddy/go.mod').read_text()),
        go_minimum(raw(CADDY, lock['caddy']['commit'], 'go.mod'))], key=go_tuple)
    version = select_go(lock['go']['version'], minimum)
    if version != lock['go']['version']:
        lock['go'].update(version=version, builder_image='golang:' + version + '-alpine@' + image_digest('library/golang', version + '-alpine'))
    subprocess.run(['go', '-C', 'outlinecaddy', 'mod', 'edit',
        '-go=' + version, '-toolchain=go' + version,
        '-require=github.com/caddyserver/caddy/v2@' + lock['caddy']['version'],
        '-require=golang.getoutline.org/tunnel-server@' + lock['source']['outline_server_version'],
        '-replace=golang.getoutline.org/tunnel-server=' + replacement['module'] + '@' + replacement['version']], check=True, env=env)
    subprocess.run(['go', '-C', 'outlinecaddy', 'mod', 'tidy'], check=True, env=env)
    record_sdk_graph(lock)
    source = commit('chore(source): pin compiled core and Caddy inputs')
    lock['source'].update(commit=source, tag=source)
    lock['release'].update(release_identity(lock['release'], lock['caddy']['version']))
    LOCK.write_text(json.dumps(lock, indent=2) + '\n')
    revision = commit('chore(release): lock tested upstream candidate identities')
    push('automation/candidate-' + revision[:20])
    outputs(mode='update', base=base, revision=revision)


def validate():
    """Run the actual required Actions job on the candidate, not on the caller's SHA."""
    guard(json.loads(LOCK.read_text()))
    mode, revision = os.environ['UPDATE_MODE'], os.environ['CANDIDATE_SHA']
    if mode not in ('update', 'release') or not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise RuntimeError('Invalid validation mode or revision')
    branch = 'automation/candidate-' + revision[:20] if mode == 'update' else 'main'
    if api('GET', '/git/ref/heads/' + branch)['object']['sha'] != revision:
        raise RuntimeError('Candidate branch moved before validation')
    dispatch = api('POST', '/actions/workflows/test.yml/dispatches', {'ref': branch})
    run_id = dispatch.get('workflow_run_id') if isinstance(dispatch, dict) else None
    if type(run_id) is not int or run_id < 1:
        raise RuntimeError('Missing source verification run ID')
    print(f'Waiting for source verification run {run_id} on {revision}', flush=True)
    path = f'/actions/runs/{run_id}'
    deadline = time.monotonic() + 95 * 60
    while time.monotonic() < deadline:
        run = api('GET', path)
        if (run['id'] != run_id or run['head_sha'] != revision or run['head_branch'] != branch
                or run['event'] != 'workflow_dispatch' or run['path'] != '.github/workflows/test.yml'):
            raise RuntimeError('Unexpected source verification run')
        if run['status'] == 'completed':
            if run['conclusion'] != 'success':
                raise RuntimeError('Source verification failed or was cancelled')
            jobs = [job for job in api('GET', path + '/jobs')['jobs'] if job['name'] == REQUIRED_JOB]
            if (len(jobs) != 1 or jobs[0]['head_sha'] != revision or jobs[0]['status'] != 'completed'
                    or jobs[0]['conclusion'] != 'success'):
                raise RuntimeError('Required source verification job did not pass on this commit')
            return
        time.sleep(20)
    raise RuntimeError('Source verification timed out')


def require_verified_check_run(revision):
    """Confirm the required GitHub Actions check run actually passed on revision."""
    query = urllib.parse.urlencode({'check_name': REQUIRED_JOB, 'per_page': 100})
    page = 1
    while True:
        payload = api('GET', f'/commits/{revision}/check-runs?{query}&page={page}')
        runs = payload.get('check_runs') if isinstance(payload, dict) else None
        if not isinstance(runs, list):
            raise RuntimeError('Unexpected check-runs response for candidate')
        for run in runs:
            if (isinstance(run, dict) and run.get('name') == REQUIRED_JOB
                    and run.get('head_sha') == revision
                    and (run.get('app') or {}).get('id') == ACTIONS_APP_ID
                    and run.get('status') == 'completed'
                    and run.get('conclusion') == 'success'):
                return run
        if len(runs) < 100:
            raise RuntimeError('Required GitHub Actions verification check did not pass on candidate')
        page += 1


def finish():
    lock = json.loads(LOCK.read_text())
    guard(lock)
    base, revision = os.environ['BASE_SHA'], os.environ['CANDIDATE_SHA']
    if not all(re.fullmatch(r'[0-9a-f]{40}', value) for value in (base, revision)):
        raise RuntimeError('Invalid candidate/base commit')
    passed = os.environ.get('VALIDATION_RESULT') == 'success' and os.environ.get('BUILD_RESULT') == 'success'
    if not passed:
        raise RuntimeError('Required validation/build failed; main and publication held')
    if api('GET', '/git/ref/heads/main')['object']['sha'] != base:
        raise RuntimeError('Main advanced during validation; refusing acceptance/publication')
    mode = os.environ['UPDATE_MODE']
    git('fetch', 'origin', revision)
    if mode == 'update':
        if not ancestor(base, revision):
            raise RuntimeError('Candidate does not descend from validated main')
        require_verified_check_run(revision)
        # GitHub branch protection does not evaluate workflow_dispatch check runs;
        # bridge the verified Actions check run with a matching commit status.
        api('POST', '/statuses/' + revision, {
            'state': 'success',
            'context': REQUIRED_JOB,
            'description': 'Verified by Core and extension verification and release build',
            'target_url': (os.environ['GITHUB_SERVER_URL'] + '/' + lock['repository']
                           + '/actions/runs/' + os.environ['GITHUB_RUN_ID']),
        })
        api('PATCH', '/git/refs/heads/main', {'sha': revision, 'force': False})
    elif mode != 'release' or revision != base:
        raise RuntimeError('Invalid publication mode')
    if api('GET', '/git/ref/heads/main')['object']['sha'] != revision:
        raise RuntimeError('Accepted main readback differs')
    print('Accepted tested canonical main ' + revision)


if __name__ == '__main__':
    try:
        {'prepare': prepare, 'validate': validate, 'finish': finish}[sys.argv[1]]()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
