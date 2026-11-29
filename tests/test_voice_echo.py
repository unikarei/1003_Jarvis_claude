"""自分の声・雑音・認識の作り話で止まらない（T-3701、ワークスペースの testing §45）。偽の VAD・偽の書き起こし。"""
import numpy as np
import pytest

import speech_to_text
from voice.web import echo, noise
from voice.web.player import BrowserPlayer
from tests.test_voice_web import make_session, wav, Fake

SAID = ["はい、Obsidianには入っています。", "ノートの追加や書き直しは「Obsidianの〇〇に△△を追加して」と言っていただければ、内容を確認してから書きます。"]


def test_is_echo():
    assert echo.is_echo("Obsidianの〇〇に△△を追加して", SAID)
    assert echo.is_echo("内容を確認してから書きます", SAID)
    assert not echo.is_echo("大洗のProject OSのAPIは何のデータベースを使えるの？", SAID)
    assert not echo.is_echo("はい", SAID)                      # 4 文字未満は判定しない
    assert not echo.is_echo("Obsidianの〇〇に△△を追加して", [])
    assert echo.is_echo("オブシディアンの", SAID)              # 英語の語を読んだ声はカタカナで書き起こされる（実機の 1 秒の音）
    assert echo.is_echo("Obsidianの何々に何々を追加して、", SAID)
    assert echo.is_thanks_only("ありがとうございました。") and not echo.is_thanks_only("ありがとうございました。最新のニュースは？")


@pytest.fixture
def voiced(monkeypatch):
    """VAD はいつも「声」とする。"""
    import faster_whisper.vad as vad
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *a, **k: [{"start": 0, "end": 100}])


@pytest.mark.parametrize("text,expected", [
    ("ちょっと待って", True), ("", False), ("ご視聴ありがとうございました", False), ("ありがとうございました。", False),
    ("Obsidianの〇〇に△△を追加して", False),
])
def test_speech_check_uses_transcript(voiced, text, expected):
    assert noise.speech_check(wav(.5, 16000), 16000, SAID, transcribe=lambda samples: text) is expected


def test_speech_check_falls_back_to_vad_without_waiting(voiced):
    assert noise.speech_check(wav(.5, 16000), 16000, SAID, transcribe=lambda samples: None) is True   # 使えない
    def broken(samples):
        raise RuntimeError("mlx")
    assert noise.speech_check(wav(.5, 16000), 16000, SAID, transcribe=broken) is True


def test_speech_check_skips_transcript_when_vad_says_no(monkeypatch):
    import faster_whisper.vad as vad
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *a, **k: [])
    assert noise.speech_check(wav(.5, 16000), 16000, SAID,
                              transcribe=lambda samples: pytest.fail("書き起こさない")) is False


def test_try_transcribe_does_not_wait(monkeypatch):
    monkeypatch.setattr(speech_to_text, "_transcribe_array", lambda audio, language="ja": "文")
    assert speech_to_text.try_transcribe(np.zeros(10, dtype=np.float32)) == "文"
    assert speech_to_text._TRANSCRIBE_LOCK.acquire(False)
    try:
        assert speech_to_text.try_transcribe(np.zeros(10, dtype=np.float32)) is None
    finally:
        speech_to_text._TRANSCRIBE_LOCK.release()


def test_player_recent_window():
    now = [100.0]
    player = BrowserPlayer(clock=lambda: now[0])
    player.enqueue(1, "前の文です。", np.zeros(160, dtype=np.float32))
    now[0] += 25
    player.enqueue(1, "今の文です。", np.zeros(160, dtype=np.float32))
    assert player.recent(echo.ECHO_SECONDS) == ["今の文です。"]       # 20 秒より前の文は使わない


def test_echo_utterance_is_not_answered(monkeypatch):
    s, events, fake = make_session()
    monkeypatch.setattr(s.player, "recent", lambda seconds: SAID)
    s.transcribe = lambda audio: "Obsidianの〇〇に△△を追加して"
    s.submit(wav(), 48000)
    events.wait("ignored")
    assert fake.handled == [] and not events.of("answer_done")       # 答えず、スキルも動かさない
    # 自分の声と重ならない発言には答える
    s.transcribe = lambda audio: "大洗のProject OSのAPIは何のデータベースを使えるの？"
    s.submit(wav(), 48000)
    events.wait("answer_done")
    assert fake.handled == ["大洗のProject OSのAPIは何のデータベースを使えるの？"]
