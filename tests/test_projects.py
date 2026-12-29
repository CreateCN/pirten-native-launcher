import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pirten_native import cli, projects
from pirten_native.checkpoint import locked


class Projects(unittest.TestCase):
    def test_aliases(self):
        before=os.umask(0o077)
        self.addCleanup(os.umask,before)
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp),contextlib.redirect_stdout(io.StringIO()) as output,contextlib.redirect_stderr(io.StringIO()):
            base=Path(tmp)/'.local/share/pirten-native'
            base.mkdir(parents=True,mode=0o700)
            root=Path(tmp)/'PirtenCopies'
            root.mkdir(mode=0o700)
            a=root/'project-aaaaaaaa'
            b=root/'project-bbbbbbbb'
            a.mkdir(mode=0o700)
            b.mkdir(mode=0o700)
            link=root/'project-cccccccc'
            link.symlink_to(b)
            def cmd(*args):
                projects.manage(list(args),cli.remember_workspace,cli.last_workspace)
            cmd('name','开发',a.name)
            cmd('use','开发')
            cmd('name','Demo')
            with self.assertRaises(SystemExit): projects.resolve('开发')
            for other in ('../admin',link.name,'project-XXXXXXXX'):
                with self.assertRaises(SystemExit): cmd('use',other)
            with self.assertRaises(SystemExit): cmd('name','Demo',b.name)
            cmd('name','测试',b.name)
            with locked(base,b):
                cmd('list')
                self.assertIn('占用中',output.getvalue())
            cmd('use','测试')
            cmd('forget','测试')
            self.assertTrue(b.exists())
            self.assertEqual(cli.last_workspace(root,base/'last-workspace'),b)
            (base/'projects.json').chmod(0o666)
            with self.assertRaises(SystemExit): projects.resolve('Demo')
