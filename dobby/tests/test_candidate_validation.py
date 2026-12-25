"""Verify that the required Actions job runs on the candidate SHA itself."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('updater', ROOT / 'dobby/upstream.py')
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
SHA = 'b' * 40
BRANCH = 'automation/candidate-' + SHA[:20]
CHECK = 'Core and extension verification'


class CandidateValidation(unittest.TestCase):
    def setUp(self):
        lock = patch.object(u, 'LOCK', ROOT / 'dobby/caddy-dbby.lock.json')
        lock.start()
        self.addCleanup(lock.stop)
        env = patch.dict(os.environ, {
            'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
            'GITHUB_REPOSITORY': 'DobbyVPN/outline-server-dbby',
            'UPDATE_MODE': 'update', 'CANDIDATE_SHA': SHA})
        env.start()
        self.addCleanup(env.stop)
        self.run_info = dict(id=45, head_sha=SHA, head_branch=BRANCH, event='workflow_dispatch',
                             path='.github/workflows/test.yml', status='completed', conclusion='success')
        self.job = dict(name=CHECK, head_sha=SHA, status='completed', conclusion='success')
        self.dispatch = {'workflow_run_id': 45}
        self.calls = []

    def api(self, method, path, body=None, **kwargs):
        self.calls.append((method, path, body))
        if path.startswith('/git/ref/heads/'):
            return {'object': {'sha': SHA}}
        if path == '/actions/workflows/test.yml/dispatches':
            return self.dispatch
        if path == '/actions/runs/45':
            return self.run_info
        if path == '/actions/runs/45/jobs':
            return {'jobs': [self.job]}
        self.fail(path)

    def verify(self):
        with patch.object(u, 'api', side_effect=self.api):
            u.validate()

    def test_dispatches_exact_candidate_and_waits_for_required_job(self):
        self.run_info.update(status='queued', conclusion=None)
        with patch.object(u.time, 'sleep', side_effect=lambda _: self.run_info.update(
                status='completed', conclusion='success')) as wait:
            self.verify()
            wait.assert_called_once()
        self.assertEqual([c for c in self.calls if c[0] != 'GET'], [
            ('POST', '/actions/workflows/test.yml/dispatches', {'ref': BRANCH})])
        self.assertEqual(self.calls[-1][1], '/actions/runs/45/jobs')

    def test_resume_only_verifies_main(self):
        os.environ['UPDATE_MODE'] = 'release'
        self.run_info['head_branch'] = 'main'
        self.verify()
        self.assertIn(('POST', '/actions/workflows/test.yml/dispatches', {'ref': 'main'}), self.calls)

    def test_moved_branch_cannot_start_validation(self):
        with patch.object(u, 'api', return_value={'object': {'sha': 'c' * 40}}) as api:
            with self.assertRaises(RuntimeError):
                u.validate()
            api.assert_called_once()

    def test_dispatch_requests_an_identifiable_run(self):
        with patch.dict(os.environ, {'GH_TOKEN': 'fixture'}), patch.object(
                u.urllib.request, 'urlopen') as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"workflow_run_id":45}'
            self.assertEqual(u.api('POST', '/actions/workflows/test.yml/dispatches',
                                   {'ref': BRANCH}), self.dispatch)
            request = send.call_args.args[0]
            self.assertEqual(request.get_header('X-github-api-version'), '2026-03-10')

    def test_timeout_does_not_accept_queued_job(self):
        self.run_info.update(status='queued', conclusion=None)
        with patch.object(u.time, 'monotonic', side_effect=[0, 0, 6000]), patch.object(
                u.time, 'sleep'), self.assertRaisesRegex(RuntimeError, 'timed out'):
            self.verify()

    def test_no_run_id_is_not_success(self):
        self.dispatch = None
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_wrong_run_or_unsuccessful_job_is_rejected(self):
        for record, changes in [
            (self.run_info, dict(id=46, head_sha='a'*40, head_branch='other', event='push',
                                 path='other.yml', conclusion='cancelled')),
            (self.job, dict(head_sha='a'*40, name='Server verification', status='queued',
                            conclusion='skipped'))]:
            for key, value in changes.items():
                with self.subTest(key=key, value=value), patch.dict(record, {key: value}):
                    with self.assertRaises(RuntimeError):
                        self.verify()

    def test_workflow_binds_checkout_to_event_and_preserves_gates(self):
        source = (ROOT / '.github/workflows/test.yml').read_text()
        update = (ROOT / '.github/workflows/upstream.yml').read_text()
        self.assertIn('  workflow_dispatch:', source)
        self.assertIn('    name: ' + CHECK, source)
        self.assertIn('ref: ${{ github.sha }}', source)
        self.assertNotIn('inputs.revision', source)
        self.assertIn('run: python3 dobby/upstream.py validate', update)
        self.assertIn('needs: [prepare, validation]', update)
        self.assertIn('needs: [prepare, validation, build]', update)
        self.assertIn('needs: [prepare, accept]', update)
        self.assertNotIn('statuses: write', source)
        self.assertEqual(update.count('statuses: write'), 1)
        accept_section = update.split('\n  accept:\n', 1)[1].split('\n  publish:\n', 1)[0]
        self.assertIn('statuses: write', accept_section)
        self.assertIn('checks: read', accept_section)
        self.assertNotIn('checks: write', update)
