"""Exercise installed zipapps, use a new ephemeral signing key for every test."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pirten_native import VERSION, lifecycle as lc, settings, updates


class SignedUpdates(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.enterContext(patch.dict(os.environ,HOME=temp.name))
        lc.target().parent.mkdir(parents=True,mode=0o700)
        settings.private(settings.location().parent)
        self.legacy=b'groups=[]\ndomains=["docs.rs"]\n'
        settings.write(settings.location(),self.legacy)
        root=Path(__file__).resolve().parents[1]
        build=runpy.run_path(str(root/'build.py'))['build']
        build(root,lc.target())
        self.initial=lc.target().read_bytes()
        self.command('update','status')
        self.folder=updates.inbox()
        self.new_version=str(lc.version(VERSION)[0]+1)+'.0.0'
        self.key=Ed25519PrivateKey.generate()
        self.pub=self.key.public_key().public_bytes_raw().hex()
        shutil.copytree(root/'src',self.home/'src',ignore=shutil.ignore_patterns('__pycache__'))
        (self.home/'src/pirten_native/__init__.py').write_text(f"VERSION='{self.new_version}'\n")
        (self.home/'pyproject.toml').write_text(f'[project]\nversion="{self.new_version}"\n')
        build(self.home,self.folder/'pirten-native')
        self.candidate=(self.folder/'pirten-native').read_bytes()
        self.sign(self.new_version)

    def command(self,*args,ok=True):
        env=dict(HOME=str(self.home),PATH='/usr/bin:/bin',LANG='C.UTF-8')
        p=subprocess.run([lc.target(),*args],env=env,stdin=subprocess.DEVNULL,
                         capture_output=True,text=True,timeout=15)
        self.assertEqual(p.returncode==0,ok,(args,p.stdout[-200:],p.stderr[-200:]))
        return p.stdout+p.stderr

    def sign(self,version):
        manifest=updates.manifest(self.candidate,version)
        settings.write(self.folder/'release.json',manifest)
        settings.write(self.folder/'release.sig',self.key.sign(updates.PREFIX+manifest))

    def test_authentication_content_and_busy_checks(self):
        self.command('update','apply',ok=False)
        self.command('update','auto','on',ok=False)
        self.command('update','trust',self.pub)
        self.command('update','trust','1'*64,ok=False)
        self.assertIn(self.new_version,self.command('update','check'))
        with lc.lock(False):
            self.command('update','apply',ok=False)
            self.command('rollback',ok=False)
        self.sign('0.0.1')
        self.assertIn('没有更高版本',self.command('update','apply'))
        self.sign(self.new_version)
        settings.write(self.folder/'release.sig',b'0'*64)
        self.command('update','apply',ok=False)
        self.sign(self.new_version)
        settings.write(self.folder/'pirten-native',self.candidate+b'changed')
        self.command('update','apply',ok=False)
        settings.write(self.folder/'pirten-native',self.candidate)
        self.sign('999.1.1')
        self.command('update','apply',ok=False)
        self.assertEqual(lc.target().read_bytes(),self.initial)
        self.assertEqual(settings.location().read_bytes(),self.legacy)
        self.command('update','untrust')
        self.command('update','check',ok=False)

    def test_manual_and_automatic_activation(self):
        self.command('update','trust',self.pub)
        self.command('update','apply')
        self.assertEqual(lc.target().read_bytes(),self.candidate)
        self.assertEqual(settings.location().read_bytes(),settings.migrate(self.legacy))
        self.command('rollback')
        self.assertEqual(lc.target().read_bytes(),self.initial)
        self.assertEqual(settings.location().read_bytes(),self.legacy)
        self.command('update','auto','on')
        with lc.lock(False):
            self.assertIn('暂缓',self.command(ok=False))
            self.command('update','status')
        self.command('--loop','--help')
        self.assertEqual(lc.target().read_bytes(),self.initial)
        result=self.command(ok=False)
        self.assertIn('已更新',result)
        self.assertIn(self.new_version,self.command('--version'))
        self.assertEqual(lc.target().read_bytes(),self.candidate)
        self.command('rollback')
        self.assertFalse(updates.trust()['auto'])
        self.assertIn(VERSION,self.command('--version'))
        self.assertEqual(lc.target().read_bytes(),self.initial)
        self.assertEqual(settings.location().read_bytes(),self.legacy)
