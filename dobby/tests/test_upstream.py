import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PATH=Path(__file__).resolve().parents[1]/'upstream.py'
spec=importlib.util.spec_from_file_location('server_upstream',PATH)
u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u)


def lock():
    return {'repository':'DobbyVPN/outline-server-dbby',
        'caddy':{'version':'v2.11.9','commit':'c'*40},
        'upstream':{'repository':'OutlineFoundation/tunnel-server','branch':'master','commit':'a'*40},
        'release':{'binary_version':'v2.11.9-r3-dbby.1'},
        'sdk':{'core':'v0.1.0','core_replacement':{'version':'v0.1.0-dbby.1','commit':'f'*40}}}


class SelectionTests(unittest.TestCase):
    def test_only_plain_published_stable_caddy_versions(self):
        for tag in ['v2.11.9-rc1','v2.11.9-dbby','dev-26Dec06','outlinecaddy/v0.0.1','2.11.9']:
            self.assertIsNone(u.stable_version(tag))
        self.assertEqual(u.stable_version('v2.11.10'),(2,11,10))

    def test_latest_release_uses_numeric_order(self):
        releases=[{'tag_name':tag} for tag in ['v2.11.9','v2.11.10','v2.12.0-rc1']]
        self.assertEqual(u.latest_stable(releases),'v2.11.10')

    def test_outline_only_update_has_new_artifact_identity(self):
        self.assertEqual(u.release_identity(lock()['release'],'v2.11.9')['binary_version'],'v2.11.9-r3-dbby.2')

    def test_caddy_update_resets_component_serial(self):
        self.assertEqual(u.release_identity(lock()['release'],'v2.12.0')['binary_version'],'v2.12.0-r3-dbby.1')

    def test_no_change_does_not_prepare_source_or_publish(self):
        with patch.object(u,'git',return_value='a'*40+'\trefs/heads/master') as git,patch.object(u,'fetch_tag') as fetch:
            self.assertEqual(u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],[{'tag_name':'v0.1.0-dbby.1'}]),{})
        fetch.assert_not_called()
        self.assertIn('refs/heads/master',git.call_args.args)

    def test_outline_master_commit_not_release_tag_is_selected(self):
        with patch.object(u,'git',return_value='b'*40+'\trefs/heads/master'),patch.object(u,'ancestor',return_value=True):
            self.assertEqual(u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],[{'tag_name':'v0.1.0-dbby.1'}]),{'outline':'b'*40})

    def test_caddy_only_update_is_selected(self):
        with patch.object(u,'git',return_value='a'*40+'\trefs/heads/master'),patch.object(u,'fetch_tag',return_value='d'*40):
            self.assertEqual(u.resolve_changes(lock(),[{'tag_name':'v2.12.0'}],[{'tag_name':'v0.1.0-dbby.1'}]),{'caddy':('v2.12.0','d'*40)})

    def test_both_changes_share_one_candidate(self):
        with patch.object(u,'git',return_value='b'*40+'\trefs/heads/master'),patch.object(u,'fetch_tag',return_value='d'*40),patch.object(u,'ancestor',return_value=True):
            self.assertEqual(set(u.resolve_changes(lock(),[{'tag_name':'v2.12.0'}],[{'tag_name':'v0.1.0-dbby.1'}])),{'caddy','outline'})

    def test_core_sdk_release_is_an_independent_update(self):
        releases=[{'tag_name':'v0.1.0-dbby.1'},{'tag_name':'v0.1.0-dbby.2'},{'tag_name':'x/v0.3.0-dbby.9'}]
        with patch.object(u,'git',return_value='a'*40+'\trefs/heads/master'),patch.object(u,'fetch_tag',return_value='f'*40) as fetch:
            self.assertEqual(u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],releases),{'sdk':('v0.1.0-dbby.2','f'*40)})
        fetch.assert_called_once_with(u.SDK,'v0.1.0-dbby.2','sdk')

    def test_sdk_release_order_uses_numeric_base_and_dobby_revision(self):
        releases=[{'tag_name':tag} for tag in ['v0.1.0-dbby.9','v0.1.0-dbby.10','v0.2.0-dbby.1','x/v0.3.0-dbby.20','v0.2.0-rc1-dbby.2']]
        self.assertEqual(u.latest_sdk(releases),'v0.2.0-dbby.1')

    def test_x_only_release_does_not_upgrade_core_or_transport(self):
        with patch.object(u,'git',return_value='a'*40+'\trefs/heads/master'),patch.object(u,'fetch_tag') as fetch:
            self.assertEqual(u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],[{'tag_name':'v0.1.0-dbby.1'},{'tag_name':'x/v0.3.0-dbby.99'}]),{})
        fetch.assert_not_called()

    def test_upstream_history_rewrite_stops_acceptance(self):
        with patch.object(u,'git',return_value='b'*40+'\trefs/heads/master'),patch.object(u,'ancestor',return_value=False):
            with self.assertRaisesRegex(RuntimeError,'rewrote accepted ancestry'):
                u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],[{'tag_name':'v0.1.0-dbby.1'}])

    def test_invalid_remote_head_is_rejected(self):
        with patch.object(u,'git',return_value='not-a-hash\trefs/heads/master'):
            with self.assertRaisesRegex(RuntimeError,'Invalid Outline'):
                u.resolve_changes(lock(),[{'tag_name':'v2.11.9'}],[{'tag_name':'v0.1.0-dbby.1'}])

    def test_upstream_toolchain_patch_requirement_is_honored(self):
        self.assertEqual(u.go_minimum('go 1.27.0\ntoolchain go1.27.4\n'),'1.27.4')

    def test_go_is_not_downgraded(self):
        self.assertEqual(u.select_go('1.27.3','1.26.0'),'1.27.3')


class AcceptanceTests(unittest.TestCase):
    def run_finish(self,validation='success',build='success',main=None,mode='update',descends=True,check_runs=None):
        context=tempfile.TemporaryDirectory();self.addCleanup(context.cleanup)
        file=Path(context.name)/'lock.json';file.write_text(json.dumps(lock()))
        candidate='a'*40 if mode=='release' else 'b'*40
        env={'GITHUB_REPOSITORY':lock()['repository'],'GITHUB_REF':'refs/heads/main',
            'GITHUB_EVENT_NAME':'workflow_dispatch','BASE_SHA':'a'*40,'CANDIDATE_SHA':candidate,
            'UPDATE_MODE':mode,'VALIDATION_RESULT':validation,'BUILD_RESULT':build,
            'GITHUB_SERVER_URL':'https://github.com','GITHUB_RUN_ID':'123'}
        if check_runs is None:
            check_runs=[{'name':u.REQUIRED_JOB,'head_sha':candidate,'app':{'id':u.ACTIONS_APP_ID},
                         'status':'completed','conclusion':'success'}]
        calls=[]
        def api(method,path,body=None,**kwargs):
            calls.append((method,path,body))
            if path=='/git/ref/heads/main':
                return {'object':{'sha':main or (candidate if any(c[0]=='PATCH' for c in calls) else 'a'*40)}}
            if path.startswith(f'/commits/{candidate}/check-runs?'):
                return {'check_runs':check_runs}
            return None
        with patch.object(u,'LOCK',file),patch.dict(os.environ,env,clear=False),patch.object(u,'api',side_effect=api),patch.object(u,'git',return_value=''),patch.object(u,'ancestor',return_value=descends):
            try:u.finish()
            except RuntimeError as error:return calls,str(error)
        return calls,None

    def test_failed_validation_holds_main(self):
        calls,error=self.run_finish(validation='failure')
        self.assertIn('validation/build failed',error)
        self.assertEqual(calls, [])

    def test_missing_image_build_holds_main(self):
        calls,error=self.run_finish(build='skipped')
        self.assertIsNotNone(error)
        self.assertFalse(any(c[0] in ('POST','PATCH') for c in calls))

    def test_main_advancement_holds_candidate(self):
        calls,error=self.run_finish(main='c'*40)
        self.assertIn('Main advanced',error)
        self.assertFalse(any(c[0] in ('POST','PATCH') for c in calls))

    def test_passing_exact_candidate_bridges_verified_check_run_and_fast_forwards(self):
        calls,error=self.run_finish()
        self.assertIsNone(error)
        mutations=[(m,p,b) for m,p,b in calls if m in ('POST','PATCH')]
        self.assertEqual(mutations,[
            ('POST','/statuses/'+'b'*40,{
                'state':'success',
                'context':u.REQUIRED_JOB,
                'description':'Verified by Core and extension verification and release build',
                'target_url':'https://github.com/DobbyVPN/outline-server-dbby/actions/runs/123',
            }),
            ('PATCH','/git/refs/heads/main',{'sha':'b'*40,'force':False}),
        ])
        check_index=next(i for i,c in enumerate(calls) if c[1].startswith('/commits/'+'b'*40+'/check-runs?'))
        status_index=next(i for i,c in enumerate(calls) if c[0]=='POST')
        patch_index=next(i for i,c in enumerate(calls) if c[0]=='PATCH')
        self.assertLess(check_index,status_index)
        self.assertLess(status_index,patch_index)

    def test_missing_or_untrusted_check_run_refuses_status_and_fast_forward(self):
        for label,runs in [
            ('empty',[]),
            ('failed',[{'name':u.REQUIRED_JOB,'head_sha':'b'*40,'app':{'id':u.ACTIONS_APP_ID},'status':'completed','conclusion':'failure'}]),
            ('wrong_app',[{'name':u.REQUIRED_JOB,'head_sha':'b'*40,'app':{'id':99999},'status':'completed','conclusion':'success'}]),
            ('wrong_sha',[{'name':u.REQUIRED_JOB,'head_sha':'c'*40,'app':{'id':u.ACTIONS_APP_ID},'status':'completed','conclusion':'success'}]),
            ('in_progress',[{'name':u.REQUIRED_JOB,'head_sha':'b'*40,'app':{'id':u.ACTIONS_APP_ID},'status':'in_progress','conclusion':None}]),
        ]:
            with self.subTest(label=label):
                calls,error=self.run_finish(check_runs=runs)
                self.assertIn('verification check did not pass',error)
                self.assertFalse(any(c[0] in ('POST','PATCH') for c in calls))

    def test_release_resume_does_not_post_status_or_patch_main(self):
        calls,error=self.run_finish(mode='release')
        self.assertIsNone(error)
        self.assertFalse(any(c[0] in ('POST','PATCH') for c in calls))

    def test_unrelated_candidate_holds_main(self):
        calls,error=self.run_finish(descends=False)
        self.assertIn('does not descend',error)
        self.assertFalse(any(c[0] in ('POST','PATCH') for c in calls))

    def test_non_main_release_context_is_rejected(self):
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':lock()['repository'],'GITHUB_REF':'refs/heads/maintenance/x','GITHUB_EVENT_NAME':'workflow_dispatch'}):
            with self.assertRaisesRegex(RuntimeError,'canonical main'):u.guard(lock())

    def test_api_http_error_surfaces_bounded_github_message(self):
        import io, urllib.error
        body = json.dumps({'message': 'Required status check is expected',
                           'errors': [{'message': 'Core and extension verification missing'}]}).encode()
        err = urllib.error.HTTPError('https://api.github.com/x', 422, 'Unprocessable Entity', {}, io.BytesIO(body))
        with patch.dict(os.environ, {'GH_TOKEN': 'secret-token', 'GITHUB_REPOSITORY': lock()['repository']}), \
             patch.object(u.urllib.request, 'urlopen', side_effect=err):
            with self.assertRaises(RuntimeError) as ctx:
                u.api('PATCH', '/git/refs/heads/main', {'sha': 'b' * 40, 'force': False})
        self.assertIn('HTTP 422: Required status check is expected; Core and extension verification missing', str(ctx.exception))
        self.assertNotIn('secret-token', str(ctx.exception))
        # Non-JSON error bodies fall back cleanly to status code only.
        raw_err = urllib.error.HTTPError('https://api.github.com/x', 502, 'Bad Gateway', {}, io.BytesIO(b'<html>gateway</html>'))
        with patch.dict(os.environ, {'GH_TOKEN': 'secret-token', 'GITHUB_REPOSITORY': lock()['repository']}), \
             patch.object(u.urllib.request, 'urlopen', side_effect=raw_err):
            with self.assertRaises(RuntimeError) as ctx:
                u.api('GET', '/git/ref/heads/main')
        self.assertEqual(str(ctx.exception), 'GitHub GET /git/ref/heads/main: HTTP 502')


class ThreeWayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.repo=Path(self.temp.name);self.previous=Path.cwd();os.chdir(self.repo);self.addCleanup(os.chdir,self.previous)
        u.git('init','-q');u.git('config','user.name','Policy test');u.git('config','user.email','test@example.invalid')
        self.write('service/core.go','upstream core\n');self.write('outlinecaddy/handler.go','upstream adapter\n')
        self.write('.github/workflows/test.yml','upstream workflow\n');self.write('dobby/owned','owned helper\n')
        self.base=u.commit('base');u.git('branch','accepted',self.base)
        self.write('service/core.go','new upstream core\n');self.write('.github/workflows/test.yml','replaced upstream workflow\n');self.new=u.commit('upstream')
        u.git('checkout','-q','accepted')
        self.write('outlinecaddy/dobby.go','retained packet adapter\n');self.write('go.mod','module example.invalid/test\n\ngo 1.25.0\nreplace golang.getoutline.org/sdk => github.com/DobbyVPN/outline-sdk-dbby v0.1.0-dbby.1\n');self.ours=u.commit('Dobby patches')

    def write(self,path,value):
        target=self.repo/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(value)

    def test_three_way_keeps_owned_workflow_and_dobby_patch(self):
        u.apply_outline_delta(self.base,self.new)
        self.assertEqual((self.repo/'service/core.go').read_text(),'new upstream core\n')
        self.assertEqual((self.repo/'.github/workflows/test.yml').read_text(),'upstream workflow\n')
        self.assertTrue((self.repo/'outlinecaddy/dobby.go').exists())
        self.assertIn('github.com/DobbyVPN/outline-sdk-dbby v0.1.0-dbby.1',(self.repo/'go.mod').read_text())
        self.assertTrue(u.ancestor(self.new,u.git('rev-parse','HEAD')))

    def test_same_upstream_inputs_reproduce_the_same_candidate_commit(self):
        u.apply_outline_delta(self.base,self.new)
        first=u.git('rev-parse','HEAD')
        u.git('reset','--hard',self.ours)
        u.apply_outline_delta(self.base,self.new)
        self.assertEqual(u.git('rev-parse','HEAD'),first)

    def test_conflict_stops_without_a_new_commit(self):
        self.write('service/core.go','Dobby conflicting repair\n');ours=u.commit('Dobby conflicting repair')
        with self.assertRaises(subprocess.CalledProcessError):u.apply_outline_delta(self.base,self.new)
        self.assertEqual(u.git('rev-parse','HEAD'),ours)
        self.assertIn('service/core.go',u.git('diff','--name-only','--diff-filter=U'))


if __name__=='__main__':unittest.main()
