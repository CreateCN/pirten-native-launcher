import tempfile
import unittest
from pathlib import Path
from pirten_native.checkpoint import History, locked
from pirten_native.cli import snapshot


class Recovery(unittest.TestCase):
    def test_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            w = base/'project-abcdefgh'
            w.mkdir(mode=0o700)
            for name in ['mesh-monitor.git', 'target', '.git']:
                (w/name).mkdir()
                (w/name/'dummy').write_text('test')
            (w/'.env').write_text('test')
            (w/'link').symlink_to('/nonexistent')
            (w/'.gitattributes').write_text('* text eol=lf export-ignore\n')
            (w/'.gitignore').write_text('*\n')
            (w/'sample').write_bytes(b'first\r\n')
            (w/'sample').chmod(0o700)
            h = History(base,w)
            c = h.save('baseline',snapshot)
            self.assertEqual(c,h.save('same',snapshot))
            (w/'sample').unlink()
            (w/'new').write_bytes(b'next')
            self.assertNotEqual(c,h.save('next',snapshot))
            d = h.restore(c[:12])
            self.assertEqual(set(p.name for p in d.iterdir()),{'.gitignore','.gitattributes','sample'})
            self.assertEqual((d/'sample').read_bytes(),b'first\r\n')
            self.assertTrue((d/'sample').stat().st_mode & 0o100)
            self.assertFalse((w/'sample').exists())
            with self.assertRaises(SystemExit):
                h.restore('../bad')
            with locked(base,w), self.assertRaises(SystemExit), locked(base,w):
                pass
