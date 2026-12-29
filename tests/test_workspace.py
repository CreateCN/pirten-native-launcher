import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest

from pirten_native import cli, quota


class Workspace(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.work=self.home/'project-abcdefgh'
        self.work.mkdir(mode=0o700)

    def test_initial_filter(self):
        for name in ['.codex','.agents','other.git','.git','target','.aws','.gnupg']:
            (self.work/name).mkdir()
            (self.work/name/'fixture').write_text('synthetic')
        for name in ['README.md','auth.toml','cookies.txt','token.json','credentials','sample.pem','.env.local','link1']:
            (self.work/name).write_text('synthetic')
        os.link(self.work/'link1',self.work/'link2')
        os.mkfifo(self.work/'fifo')
        (self.work/'copy').symlink_to('README.md')
        dest=self.home/'dst'
        dest.mkdir(mode=0o700)
        with contextlib.redirect_stdout(io.StringIO()): cli.snapshot(self.work,dest)
        self.assertEqual(list(dest.iterdir()),[dest/'README.md'])
        self.assertEqual((self.work/'README.md').read_text(),'synthetic')

    def test_resume_rejects_project_overrides_and_external_references(self):
        inside=self.work/'sub'
        inside.mkdir()
        for name in ['.codex','.agents','.mcp.json','.ssh','.aws','.gnupg','credentials.json']:
            bad=inside/name
            bad.mkdir()
            with self.subTest(name=name),self.assertRaises(SystemExit): cli.verify_resume(self.work)
            bad.rmdir()
        for target in ['../../host','/outside','ref','../sub/ref']:
            link=inside/'ref'
            link.symlink_to(target)
            with self.subTest(target=target),self.assertRaises(SystemExit): cli.verify_resume(self.work)
            link.unlink()
        (inside/'ok').symlink_to('../README.md')
        (inside/'chain').symlink_to('ok')
        cli.verify_resume(self.work)
        (inside/'to-root').symlink_to('..')
        (inside/'indirect').symlink_to('to-root/../outside')
        with self.assertRaises(SystemExit): cli.verify_resume(self.work)
        alias=self.home/'project-alias000'
        alias.symlink_to(self.work)
        with self.assertRaises(SystemExit): cli.verify_resume(alias)

    def test_only_closed_cargo_link_sets(self):
        build=self.work/'clashtui/target'
        build.mkdir(parents=True)
        (build/'a').write_text('artifact')
        os.link(build/'a',build/'b')
        cli.verify_resume(self.work)
        os.link(build/'b',self.home/'outside')
        with self.assertRaises(SystemExit): cli.verify_resume(self.work)
        (self.home/'outside').unlink()
        os.link(build/'a',self.work/'outside-build')
        with self.assertRaises(SystemExit): cli.verify_resume(self.work)
        (self.work/'outside-build').unlink()
        os.mkfifo(self.work/'fifo')
        with self.assertRaises(SystemExit): cli.verify_resume(self.work)

    def test_preserve_private_file_modes(self):
        text=self.work/'file'
        text.write_text('example')
        text.chmod(0o640)
        dest=self.home/'other'
        dest.mkdir()
        with quota.directory(self.work) as fd:
            quota.tree(fd,16384,dest)
        self.assertEqual((dest/'file').stat().st_mode&0o777,0o640)
