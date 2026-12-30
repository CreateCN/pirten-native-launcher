import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

from pirten_native import cli, session

ROUND = """
from pathlib import Path
import sys
number,phase=sys.argv[-2:]
print(phase)
if number=='2': sys.exit(21)
Path(sys.argv[1],'HANDOFF.md').write_text(phase+number)
print('verified' if phase=='review' else 'next_review')
"""


class Resume(unittest.TestCase):
    def test_resume_allows_development_and_review_agents(self):
        with tempfile.TemporaryDirectory() as root:
            base=Path(root)
            work=base/'project-12345678'
            work.mkdir(mode=0o700)
            path=base/(work.name+'.session.json')
            session.start(path,work,'synthetic',12,True,3,'a'*40,auditors=2)
            saved=session.load(path,work)
            self.assertEqual(saved['agents'],3)
            self.assertEqual(saved['auditors'],2)

    def test_review_and_budget(self):
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stdout(io.StringIO()):
            base=Path(root)
            work=base/'project-12345678'
            work.mkdir(mode=0o700)
            path=base/(work.name+'.session.json')
            def run(limit,resume):
                return cli.run_milestone([sys.executable,'-I','-c',ROUND,str(work)],{},'synthetic',limit,
                                         work,base/'last',True,0,True,True,resume)
            self.assertEqual(run(2,False),21)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            saved=session.load(path,work)
            self.assertTrue(saved['review'])
            self.assertEqual(saved['used'],2)
            with self.assertRaises(SystemExit):
                run(2,True)
            self.assertEqual(run(3,True),0)
            self.assertFalse(path.exists())
            self.assertEqual(run(2,False),21)
            (work/'changed').touch()
            self.assertEqual(run(3,True),26)
            self.assertEqual(run(4,True),0)
            with self.assertRaises(SystemExit):
                session.start(path,work,'password=synthetic',2,True,0,'a'*40)
            self.assertFalse(path.exists())
            path.write_text('{}')
            with self.assertRaises(SystemExit):
                session.load(path,work)
