import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pirten_native import cli, settings


class Settings(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ,HOME=tmp.name))
        self.path=settings.location()
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors=self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_legacy(self):
        old=b'groups=["pypi"]\ndomains=["go.dev"]\n'
        data,version=settings.parse(old)
        self.assertEqual(version,0)
        self.assertEqual(data['proxy']['mode'],'direct')
        self.assertFalse(data['resources']['enabled'])
        self.assertEqual(data['routing']['web'],'auto')
        self.assertEqual(settings.allowed(data),{'pypi.org','files.pythonhosted.org','go.dev'})
        new=settings.migrate(old)
        self.assertEqual(settings.parse(new),(data,1))
        self.assertEqual(settings.migrate(new),new)
        settings.private(self.path.parent)
        self.path.write_bytes(old)
        self.path.chmod(0o600)
        settings.manage(['migrate'])
        self.assertEqual(self.path.read_bytes(),new)
        settings.manage(['migrate'])
        self.assertEqual(len(list(settings.backup_dir().iterdir())),1)

    def test_backup_and_restore(self):
        settings.initialize()
        with self.assertRaises(ValueError): settings.initialize()
        cfg,raw=settings.load()
        self.assertEqual(raw,settings.TEMPLATE.encode())
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        settings.manage(['set','disk.workspace_mib','256'])
        backup=next(settings.backup_dir().iterdir())
        self.assertEqual(backup.stat().st_mode&0o777,0o600)
        self.assertEqual(backup.read_bytes(),raw)
        self.assertEqual(settings.load()[0]['disk']['workspace_mib'],256)
        with self.assertRaises(ValueError): settings.save(raw,raw)
        with self.assertRaises(ValueError): settings.restore('../network.toml')
        settings.manage(['restore',backup.name])
        self.assertEqual(settings.load(),(cfg,raw))
        backup.write_bytes(b'groups=[]')
        with self.assertRaises(ValueError): settings.restore(backup.name)
        with self.assertRaises(SystemExit): settings.manage(['set','budget.max_requests','400'])
        self.assertEqual(settings.load(),(cfg,raw))

    def test_invalid_and_no_disclosure(self):
        settings.initialize()
        before=self.path.read_bytes()
        for key,new in [('proxy.url','http://demo:SYNTHETIC@localhost:7890'),('domains','api.pirten.com'),
                        ('domains','127.0.0.1'),('domains','x.ts.net'),('domains','*.com'),('groups','x'),
                        ('budget.max_cost_cents','5'),('resources.enabled','1'),('disk.min_free_mib','63')]:
            with self.subTest(key=key),self.assertRaises(SystemExit): settings.manage(['set',key,new])
        self.assertNotIn('SYNTHETIC',self.errors.getvalue())
        self.assertEqual(before,self.path.read_bytes())
        self.assertFalse(settings.backup_dir().exists())
        for raw in (b'schema_version=3',b'[unknown]',b'schema_version=true',b'groups=["x"]',
                    b'[proxy]\nmode=4',b'groups=[]\n[resources]\nenabled=0',b'secret="SYNTHETIC"'):
            with self.assertRaises(ValueError): settings.parse(raw)
        self.path.chmod(0o622)
        with self.assertRaises(ValueError): settings.load()
        self.path.chmod(0o600)
        second=self.path.with_name('alias')
        os.link(self.path,second)
        with self.assertRaises(ValueError): settings.load()
        second.unlink()
        second.symlink_to(self.path)
        with self.assertRaises(OSError): settings.load(second)

    def test_roundtrip(self):
        data=settings.parse(settings.TEMPLATE.encode())[0]
        updates={'budget.input_cents_per_million':'500','budget.output_cents_per_million':'1500',
                 'budget.max_cost_cents':'120','proxy.url':'socks5h://127.0.0.1:8765',
                 'routing.web':'proxy','resources.cpu_percent':'350','groups':'github,go',
                 'domains':'DOCS.rs，go.dev,go.dev','disk.min_free_mib':'512'}
        for name,text in updates.items():
            cfg=settings.changed(data,name,text)
            self.assertEqual(settings.parse(settings.render(cfg))[0],cfg)
            data=cfg
        self.assertIn('docs.rs',settings.allowed(data))
        self.assertEqual(data['budget']['max_cost_cents'],120)
        self.assertEqual(data['resources']['cpu_percent'],350)
        self.assertEqual(cli.endpoint(data['proxy']['url']),('socks5h','127.0.0.1',8765))
