import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from pirten_native import toolchain as tc, lifecycle as lc


class RustHelpers(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ,HOME=temp.name))
        self.root=lc.data()/tc.RUST

    def test_tamper_or_link(self):
        self.root.mkdir(parents=True,mode=0o700)
        data=b'synthetic'
        with patch.object(tc,'TOOLS',{'example':lc.digest(data)}):
            file=self.root/'example'
            file.write_bytes(data)
            file.chmod(0o700)
            self.assertEqual(tc.validate(),self.root)
            file.write_bytes(b'modified')
            with self.assertRaises(lc.MaintenanceError): tc.validate()
            file.write_bytes(data)
            os.link(file,self.root/'duplicate')
            with self.assertRaises(lc.MaintenanceError): tc.validate()
            file.unlink()
            file.symlink_to('duplicate')
            with self.assertRaises(lc.MaintenanceError): tc.validate()

    def test_never_extract_unverified_packages(self):
        lc.data().mkdir(parents=True,mode=0o700)
        for name in tc.PACKAGES: (Path.home()/name).write_bytes(b'fake')
        with patch.object(tc.subprocess,'run') as run,self.assertRaises(lc.MaintenanceError):
            tc.install(Path.home())
        run.assert_not_called()
        self.assertFalse(self.root.exists())
