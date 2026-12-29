import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pirten_native import cli, meter, reviewers, runtime, session


class ReviewTests(unittest.TestCase):
    def test_command(self):
        base=['bwrap','--bind','/copy','/workspace','--ro-bind','/run/a','/run/pirten/api.sock',
              '--ro-bind','/run/b','/run/pirten/web.sock','inner','loop']
        actual=reviewers.command(base,Path('/copy'),1)
        self.assertEqual(actual,['bwrap','--ro-bind','/copy','/workspace','--ro-bind','/run/a',
                                 '/run/pirten/api.sock','inner','audit','1'])
        self.assertIn('--bind',base)
        for bad in (base+['extra'],['--bind']+base,base[4:]):
            with self.assertRaises(SystemExit): reviewers.command(bad,Path('/copy'),1)
        with self.assertRaises(SystemExit): reviewers.command(base,Path('/other'),1)

    def test_reports(self):
        for bad in ('null','[]','{}','{','{"status":"complete","evidence":" "}',
                    '{"status":"complete","evidence":2}','{"status":"other","evidence":"ok"}'):
            self.assertEqual(reviewers.parse(bad),('error',''))
        result=reviewers.parse(json.dumps(dict(status='continue',evidence='password=demo')))
        self.assertEqual(result,('continue','〔可能含敏感内容，已隐藏〕'))

    def test_no_completion_after_veto(self):
        worker="""from pathlib import Path
import sys
number,phase=sys.argv[-2:]
print(phase)
Path(sys.argv[1],'HANDOFF.md').write_text(phase+number)
print('verified' if phase=='review' else 'next_review')
"""
        for code,expected in ((0,26),(20,20),(29,29)):
            with self.subTest(code=code),tempfile.TemporaryDirectory() as root,contextlib.redirect_stdout(io.StringIO()):
                base=Path(root)
                work=base/'project-12345678'
                work.mkdir(mode=0o700)
                guard=runtime.Runtime(SimpleNamespace(),None,meter.Ledger(base,work,{}))
                with patch.object(reviewers,'run',return_value=(code,[{'status':'continue'}],True)) as review:
                    status=cli.run_milestone([sys.executable,'-I','-c',worker,str(work)],{},
                            'synthetic',2,work,base/'last',True,0,True,True,guard=guard,auditors=2)
                self.assertEqual(status,expected)
                self.assertEqual(review.call_count,1)
                saved=session.load(base/(work.name+'.session.json'),work)
                self.assertEqual(saved['auditors'],2)
                self.assertEqual(saved['review'],bool(code))
                self.assertEqual((work/'HANDOFF.md').read_text(),'work1' if code else 'review2')
