"""Jarvis 自身の声の回り込み（エコー）と、音声認識の作り話の判定（上位 spec §3.8 A、ADR-0048、T-3701）。

ブラウザの声の会話で、スピーカーから出た Jarvis の声がマイクに入ると、Silero VAD は「声」と判定し、
書き起こしは Jarvis の読み上げた文になる（2026-11-29 22:18、自分の声で obsidian-note が動いた）。
直近に読み上げた文と、書き起こしの 2 文字ずつの並びを比べて判定する。標準ライブラリだけ。
"""
from __future__ import annotations

import re
import unicodedata

ECHO_SECONDS = 20.0            # 読み上げた文をエコーの判定に使う長さ
ECHO_OVERLAP = 0.6             # 書き起こしの 2 文字ずつの並びのうち、読み上げた文にあるものの割合
ECHO_MIN_CHARS = 4             # これより短い書き起こしは判定しない（「はい」「うん」など）
# 雑音を書き起こした作り話（voice_chat.NOISE_TEXTS に加えて、割り込みの確認では「ありがとうございました」だけの文も）
_THANKS_ONLY = re.compile(r"^(?:どうも)?ありがとうございました$")


# 読み上げた文の英語の語と、書き起こしのカタカナをそろえる（「Obsidian」を読んだ声は「オブシディアン」と書き起こされる）
READINGS = {"obsidian": "オブシディアン", "jarvis": "ジャービス", "claude": "クロード", "codex": "コーデックス",
            "ollama": "オラマ", "insight": "インサイト", "reporter": "レポーター", "report": "レポート",
            "project": "プロジェクト", "openai": "オープンエーアイ", "nvidia": "エヌビディア", "api": "エーピーアイ",
            "os": "オーエス", "ai": "エーアイ", "todo": "トゥードゥー", "scan": "スキャン", "physical": "フィジカル"}
_WORD = re.compile(r"[a-z]+")


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = _WORD.sub(lambda m: READINGS.get(m.group(0), m.group(0)), t)
    return re.sub(r"[\s、。,.!！?？・「」『』()（）〜~ー\-…]", "", t)


def _bigrams(text: str) -> set[str]:
    return {text[i:i + 2] for i in range(len(text) - 1)}


def is_echo(text: str, spoken: list[str] | tuple[str, ...]) -> bool:
    """書き起こし text が、直近に読み上げた文 spoken の回り込みか。"""
    t = _norm(text)
    if len(t) < ECHO_MIN_CHARS or not spoken:
        return False
    heard = _bigrams(t)
    said = set()
    for sentence in spoken:
        said |= _bigrams(_norm(sentence))
    if not heard or not said:
        return False
    return len(heard & said) / len(heard) >= ECHO_OVERLAP


def is_thanks_only(text: str) -> bool:
    """「ありがとうございました」だけの文（雑音の書き起こしに多い。割り込みの確認では声とみなさない）。"""
    return _THANKS_ONLY.match(_norm(text)) is not None
