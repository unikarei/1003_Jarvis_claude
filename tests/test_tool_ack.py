"""待ち時間の声（T-3804、ワークスペースの testing §52）。"""
import time

import conversation_tools
import llm
import orchestrator as orc
from voice.web import session as web
from tests.test_voice_web import make_session


def _session_with_turn():
    s, events, fake = make_session()
    spoken = []
    s.speaker.say = lambda text, turn=None: spoken.append((text, turn))
    s.speaker.turn = 5
    return s, spoken


def test_ack_only_once_after_wait_and_before_speaking():
    s, spoken = _session_with_turn()
    started, acked = {"value": False}, {"value": False}
    s._tool_ack(5, "news_top", started, acked, time.monotonic())              # すぐの道具は言わない
    assert spoken == []
    s._tool_ack(5, "news_top", started, acked, time.monotonic() - 2)
    s._tool_ack(5, "insight_report", started, acked, time.monotonic() - 2)    # 2 つ目の道具は言わない
    assert spoken == [("ニュースを確認しますね。", 5)]
    s2, spoken2 = _session_with_turn()
    s2._tool_ack(5, "news_top", {"value": True}, {"value": False}, time.monotonic() - 2)   # もう話している
    s2._tool_ack(4, "news_top", {"value": False}, {"value": False}, time.monotonic() - 2)  # 古い発言
    s2._tool_ack(5, "memory_note", {"value": False}, {"value": False}, time.monotonic() - 2)   # 書き込みは言わない
    assert spoken2 == []


def test_acks_have_no_findings():
    for phrase in web.TOOL_ACKS.values():
        assert len(phrase) <= 16 and not any(ch.isdigit() for ch in phrase)


class Handle:
    def __init__(self, replies):
        self.replies = list(replies)

    def ask(self, message, on_text, cancel=None):
        return self.replies.pop(0), False


def test_conversation_tools_notifies_before_running(monkeypatch):
    seen = []
    ctx = orc.Context()
    ctx.on_tool = seen.append
    monkeypatch.setattr(conversation_tools, "execute", lambda ctx, name, args: ("結果", True))
    text, used = conversation_tools.answer(
        Handle(['{"jarvis_tool":{"name":"news_top","arguments":{"request":"今日"}}}', "答えです。"]), "質問", ctx, lambda _: None)
    assert text == "答えです。" and seen == ["news_top"] and used == ["news_top"]
