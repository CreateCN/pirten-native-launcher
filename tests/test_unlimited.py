import tempfile
import unittest
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace

from pirten_native import meter, session
from pirten_native import cli
from pirten_native.tui import Panel


class UnlimitedRounds(unittest.TestCase):
    def test_short_cli_aliases_are_documented_by_help(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit):
                cli.main(['--help'])
        text = output.getvalue()
        for flag in ('--auto', '-w WORKSPACE', '-r MAX_ROUNDS', '-u', '--infinite'):
            self.assertIn(flag, text)

    def test_round_budget_is_derived_from_rounds(self):
        opts = SimpleNamespace(max_rounds=18, requests_per_round=None,
                               max_requests=None)
        self.assertEqual(meter.derive_round_requests(opts,
                         {'requests_per_round': 90}), 1620)

    def test_explicit_request_cap_wins(self):
        opts = SimpleNamespace(max_rounds=18, requests_per_round=90,
                               max_requests=300)
        self.assertIsNone(meter.derive_round_requests(opts,
                          {'requests_per_round': 90}))

    def test_unlimited_rounds_keep_configured_request_cap(self):
        opts = SimpleNamespace(max_rounds=None, requests_per_round=90,
                               max_requests=None)
        self.assertIsNone(meter.derive_round_requests(opts,
                          {'requests_per_round': 90}, unlimited=True))

    def test_unlimited_request_cap_is_explicit(self):
        opts = SimpleNamespace(max_requests='unlimited', max_rounds=12,
                               requests_per_round=90)
        self.assertEqual(meter.overrides(opts)['max_requests'], 0)
        self.assertEqual(meter.summary({'limits': meter.validate({'max_requests': 0}, allow_unlimited=True),
                                       'requests': 0, 'round_requests': 0,
                                       'http': 0, 'ws': 0, 'reports': 0,
                                       'input': 0, 'output': 0, 'traffic': {}})
                         .split(' · ')[0], 'API 0/∞')

    def test_unlimited_request_cap_does_not_stop_ledger(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            work = base / 'project-abcdefgh'
            work.mkdir(mode=0o700)
            ledger = meter.Ledger(base, work, {'max_requests': 0})
            progress = {}
            ledger.begin(progress)
            self.assertFalse(ledger.reached())

    def test_unlimited_session_roundtrips(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            work = base / 'project-abcdefgh'
            work.mkdir(mode=0o700)
            path = base / 'session.json'
            session.start(path, work, 'synthetic', None, True, 0, 'a' * 40)
            saved = session.load(path, work)
            self.assertTrue(saved['unlimited'])
            self.assertEqual(saved['limit'], 0)
            self.assertEqual(saved['used'], 0)

    def test_tui_draw_handles_unlimited_without_division(self):
        panel = Panel(True, 0, None, 'workspace-write')
        panel.count = 3
        panel.draw()
        self.assertIsNone(panel.limit)


if __name__ == '__main__':
    unittest.main()
