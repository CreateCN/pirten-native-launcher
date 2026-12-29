import contextlib
import io
import unittest

from pirten_native.tui import Panel, preview


class TuiModel(unittest.TestCase):
    def test_separates_development_and_review_agents(self):
        panel = Panel(True, 3, 12, 'workspace-write', auditors=2)
        self.assertEqual(panel.agents, 3)
        self.assertEqual(panel.auditors, 2)
        panel.key(b'7')
        self.assertEqual(panel.page, 7)
        panel.key(b'?')
        self.assertEqual(panel.page, 7)
        panel.key(b'2')
        self.assertEqual(panel.page, 2)

    def test_agent_page_has_role_and_state_rows(self):
        panel = Panel(True, 2, 12, 'workspace-write', auditors=1)
        panel.set_agent('child-1', '开发子 Agent', '运行中', '执行测试')
        panel.set_agent('reviewer-1', '复核 Agent 1', '完成', '未发现阻塞')
        rows = '\n'.join(panel.agent_rows())
        self.assertIn('[RUN] 开发子 Agent child-1', rows)
        self.assertIn('[OK] 复核 Agent 1 reviewer-1', rows)

    def test_scroll_and_pause_controls_remain_available(self):
        panel = Panel(True, 0, 1, 'workspace-write')
        panel.key(b'k')
        self.assertEqual(panel.offset, 1)
        panel.key(b'g')
        self.assertEqual(panel.offset, 0)
        panel.key(b'P')
        self.assertTrue(panel.pause)
        panel.key(b'p')
        self.assertFalse(panel.pause)

    def test_keyboard_navigation_search_and_role_filter(self):
        panel = Panel(True, 1, 4, 'workspace-write')
        panel.key(b'\t')
        self.assertEqual(panel.page, 2)
        panel.key(b'/')
        panel.key(b'c')
        panel.key(b'a')
        panel.key(b't')
        panel.key(b'\r')
        self.assertEqual(panel.query, 'cat')
        self.assertFalse(panel.input_mode)
        panel.key(b'f')
        self.assertEqual(panel.filter_role, 'main')

    def test_stop_key_requests_safe_shutdown(self):
        panel = Panel(True, 1, 4, 'workspace-write')
        with self.assertRaises(KeyboardInterrupt):
            panel.key(b'S')
        self.assertTrue(panel.stop_requested)

    def test_preview_continues_to_hide_sensitive_text(self):
        self.assertEqual(preview('Authorization: Bearer {{TOKEN_abc123}}'), '〔可能含敏感内容，已隐藏〕')
        self.assertEqual(preview('正常状态消息'), '正常状态消息')

    def test_message_history_is_bounded_under_event_burst(self):
        panel = Panel(True, 2, 12, 'workspace-write')
        with contextlib.redirect_stdout(io.StringIO()):
            for index in range(1000):
                panel.add(f'event {index}', role=index % 2 == 0)
        self.assertEqual(len(panel.history), 300)
        self.assertIn('event 999', panel.history[-1][0])


if __name__ == '__main__':
    unittest.main()
