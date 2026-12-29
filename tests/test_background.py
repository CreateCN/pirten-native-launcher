import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from pirten_native import cli, background, session


class Jobs(unittest.TestCase):
    @patch.object(background.subprocess,'run')
    def test_private_notification(self,run):
        run.return_value.returncode=0
        self.assertTrue(background.notify(27))
        self.assertEqual(run.call_args.args[0][-1],background.OUTCOMES[27])
        run.side_effect=FileNotFoundError()
        self.assertFalse(background.notify(0))

    def test_stalled_exit(self):
        program="""
from pathlib import Path
import sys
print('work')
Path(sys.argv[1],'HANDOFF.md').write_text('log '+sys.argv[-2])
print('next_work')
"""
        with tempfile.TemporaryDirectory() as tmp,contextlib.redirect_stdout(io.StringIO()):
            base=Path(tmp)
            work=base/'project-12345678'
            work.mkdir(mode=0o700)
            job=background.Job(base,work)
            code=cli.run_milestone([sys.executable,'-I','-c',program,str(work)],{},'demo',8,work,
                                   base/'last',True,0,True,True,job=job)
            self.assertEqual(code,27)
            self.assertEqual(session.load(job.journal,work)['used'],3)
            self.assertNotIn('demo',job.file.read_text())
