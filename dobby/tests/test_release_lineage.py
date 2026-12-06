import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('server_release',ROOT/'release.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)


class ReleaseLineageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.repo=Path(self.temp.name);self.previous=Path.cwd();os.chdir(self.repo);self.addCleanup(os.chdir,self.previous)
        self.git('init','-q');self.git('config','user.name','Lineage test');self.git('config','user.email','test@example.invalid')
        (self.repo/'file').write_text('core\n');self.core=self.commit('core')
        self.git('branch','foreign',self.core)
        (self.repo/'outlinecaddy').mkdir();(self.repo/'outlinecaddy/source.go').write_text('extension\n');self.source=self.commit('source')
        (self.repo/'dobby').mkdir();(self.repo/'dobby/recipe').write_text('recipe\n');self.recipe=self.commit('recipe')
        self.lock=json.loads((ROOT/'caddy-dbby.lock.json').read_text())
        self.lock['source'].update(commit=self.source,tag=self.source)
        self.lock['source']['outline_server_replacement'].update(commit=self.core,version='v0.0.0-20260101000000-'+self.core[:12])
        self.file=self.repo/'lock.json'

    def git(self,*args):return subprocess.check_output(['git',*args],text=True,stderr=subprocess.PIPE).strip()
    def commit(self,message):
        self.git('add','--all');self.git('commit','-qm',message);return self.git('rev-parse','HEAD')

    def invoke(self):
        self.file.write_text(json.dumps(self.lock))
        previous=Path.cwd()
        os.chdir(self.repo/'dobby')
        try:
            with patch.object(r,'LOCK',self.file),patch.dict(os.environ,{'GITHUB_ENV':str(self.repo/'environment')}):
                r.load_environment()
        finally:
            os.chdir(previous)

    def test_exact_source_and_core_ancestors_are_accepted(self):
        self.invoke()
        values=(self.repo/'environment').read_text()
        self.assertIn('SOURCE_SHA='+self.source,values)
        self.assertIn('WRAPPER_SHA='+self.recipe,values)

    def test_runtime_changes_require_a_new_source_pin(self):
        (self.repo/'outlinecaddy/source.go').write_text('unlocked runtime change\n')
        self.commit('unlocked source')
        with self.assertRaisesRegex(RuntimeError,'Source files changed after pinned source'):
            self.invoke()

    def test_root_changes_require_a_new_compiled_core_pin(self):
        (self.repo/'file').write_text('unlocked core change\n')
        source=self.commit('unlocked core')
        self.lock['source'].update(commit=source,tag=source)
        with self.assertRaisesRegex(RuntimeError,'Core files changed after pinned compiled-core'):
            self.invoke()

    def test_unmerged_source_is_rejected(self):
        self.git('checkout','-q','foreign')
        (self.repo/'file').write_text('unmerged alternative\n');foreign=self.commit('unmerged source')
        self.git('checkout','-q',self.recipe)
        self.lock['source'].update(commit=foreign,tag=foreign)
        with self.assertRaises(subprocess.CalledProcessError):self.invoke()
        self.assertFalse((self.repo/'environment').exists())


if __name__=='__main__':unittest.main()
