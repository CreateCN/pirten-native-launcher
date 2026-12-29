import os
import tempfile
import unittest
from pathlib import Path
from pirten_native import quota

class Quota(unittest.TestCase):
    def test_settings(self):
        for cfg in ({'workspace_mib':True},{'workspace_mib':1},{'min_free_mib':-1},{'unknown':1}):
            with self.assertRaises(ValueError): quota.validate(cfg)
        with self.assertRaises(quota.DiskError):
            quota.check(Path('/tmp/example'),quota.validate(dict(min_free_mib=1048576)))

    def test_external_hardlinks_and_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            src=base/'project'
            src.mkdir()
            other=base/'dummy'
            other.write_text('synthetic')
            os.link(other,src/'x')
            with quota.directory(src) as fd:
                with self.assertRaises(quota.DiskError): quota.tree(fd,4096)
                (src/'x').unlink()
                (src/'x').write_bytes(b'abcdef')
                with self.assertRaises(quota.DiskError): quota.tree(fd,5)
                (src/'symlink').symlink_to(other)
                dest=base/'dest'
                dest.mkdir()
                quota.tree(fd,4096,dest)
                self.assertTrue((dest/'symlink').is_symlink())
