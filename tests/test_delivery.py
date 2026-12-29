import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from pirten_native import delivery as d
from pirten_native.cli import snapshot
from pirten_native.checkpoint import History


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.work=self.base/'project-12345678'
        self.work.mkdir()
        self.h=History(self.base,self.work)
        self.file=self.work/'有 空格'
        self.file.write_bytes(b'old\r\n')
        self.c=self.h.save('initial',snapshot)

    def test_roundtrip(self):
        self.file.write_bytes(b'new\r\n')
        self.file.chmod(0o700)
        (self.work/'extra').write_text('example')
        (self.work/'.env').write_text('ignored')
        c2=self.h.save('two',snapshot)
        self.file.unlink()
        c3=self.h.save('three',snapshot)
        self.assertEqual(d.pair(self.h,None,None),(c2,c3))
        self.assertEqual(d.pair(self.h,self.c[:8],c2[:9]),(self.c,c2))
        for end in (c2,c3):
            patch=d.checked_patch(self.h,self.c,end)
            self.assertNotIn(b'ignored',patch)
            dest=d.export(self.base,self.work,self.c,end,patch)
            self.assertEqual(json.loads((dest/'manifest.json').read_text())['sha256'],hashlib.sha256(patch).hexdigest())
            self.assertEqual((dest/'changes.patch').stat().st_mode&0o777,0o600)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.h.head(),c3)
        for token in ('--help','../../bad',c3):
            with self.assertRaises(SystemExit): d.pair(self.h,token,c2)

    def test_refusal(self):
        for content in (b'\0binary',b'\x1b[2J',b'password=synthetic',b'bad\xff'):
            self.file.write_bytes(content)
            with self.assertRaises(SystemExit):
                d.checked_patch(self.h,self.c,self.h.save('sample',snapshot))
        for name in ('../escape','a/.git/config','a/secret.pem','a\nb'):
            with self.assertRaises(SystemExit): d.validate_path(name)
        self.assertFalse((self.base/'exports').exists())
