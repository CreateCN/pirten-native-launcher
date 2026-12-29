import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from pirten_native import cli


class AgentOptions(unittest.TestCase):
    def test_development_and_review_agents_can_be_combined(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as result:
                cli.main(['--loop', '--subagents', '2', '--isolated-agents', '2',
                          '--max-rounds', '2', '--workspace', str(Path(tmp) / 'missing')])
        self.assertIn('请指定独立项目目录', str(result.exception))
        self.assertNotIn('不能与 --subagents 同用', err.getvalue())


if __name__ == '__main__':
    unittest.main()
