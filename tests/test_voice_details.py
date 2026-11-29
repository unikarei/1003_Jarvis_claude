"""声の会話の細かい直し（T-3606、ワークスペースの testing §44）。"""
import pytest

import briefing
import orchestrator as orc
import prompts
import speech_to_text
from voice.web import turn_end
from voice.web.session import APPROVAL_SPOKEN, approval_spoken


@pytest.mark.parametrize("text", ["継続する前に今そのいろんなホラー、なんだっけ。", "ここ1週間くらいの重要なニュースを10個くらい。",
                                  "11月28日に最新レポート出てるじゃん。", "この開発をちょっと継続しようと思うんだけど"])
def test_continues(text):
    assert turn_end.continues(text)


@pytest.mark.parametrize("text", ["教えて。", "こんにちは。", "そうなの？", "分かった、ありがとう。"])
def test_does_not_continue(text):
    assert not turn_end.continues(text)


def test_vocabulary_has_new_words():
    for word in ("題目", "列記", "おととい", "フィジカルAI", "インサイトレポーター", "集客レポート", "インプレッション"):
        assert word in speech_to_text.VOCABULARY


def test_prompt_treats_short_followups_as_continuation():
    assert "直前の依頼の続き" in prompts.PERSONA and "「うまく聞き取れませんでした」と言わない" in prompts.PERSONA


def test_backchannel_is_silent_in_voice_only():
    assert orc._chat({"question": "うん。"}, orc.Context(voice=True), "うん。") == ("", [])
    assert orc._chat({"question": "うん。"}, orc.Context(), "うん。") == ("はい。", [])


def test_tool_consent_is_spoken_with_its_purpose():
    prompt = ("ツール news_top の初回承認: 集めたニュースを重要度の順に読む（外部通信・保存なし）。\n"
              '今回の入力: {"request": "今日"}\n許可しますか？ [y/N] > ')
    assert approval_spoken(prompt) == "初めて使う道具の承認です。集めたニュースを重要度の順に読む。画面で確認してください。"
    assert approval_spoken("「x」を実行します。書き込みがあります。実行しますか？ [y/N] > ") == APPROVAL_SPOKEN


def test_briefing_lists_six_daily_reports(monkeypatch):
    text = "\n".join(briefing._reports())
    assert "6 分野（製造業・民泊・ニュース・ピアノ・不動産・トレード）" in text and "両方を分けて答える" in text
