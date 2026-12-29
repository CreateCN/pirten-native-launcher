from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
import zipfile

from pirten_native import VERSION


class Build(unittest.TestCase):
    def test_reproducible_zipapp(self):
        root=Path(__file__).resolve().parents[1]
        build=runpy.run_path(str(root/'build.py'))['build']
        with tempfile.TemporaryDirectory() as dest:
            a,b=(Path(dest)/name for name in ('one','two'))
            for file in (a,b): build(root,file)
            self.assertEqual(a.read_bytes(),b.read_bytes())
            self.assertEqual(a.stat().st_mode&0o777,0o700)
            self.assertEqual(subprocess.check_output([a,'--version']).decode().strip(),'Pirten Native '+VERSION)
            with zipfile.ZipFile(a) as archive:
                self.assertIsNone(archive.testzip())
                self.assertTrue(all(name.endswith('.py') and not name.startswith('/') for name in archive.namelist()))
