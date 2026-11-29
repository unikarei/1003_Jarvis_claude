"""道具の結果の日付と状態（T-3802、ワークスペースの testing §50）。"""
from datetime import date, datetime, timedelta

import pytest

import daily_runs
import db
import jarvis_mcp
import knowledge_engine as ke
import news_rank
from tests.test_ir_reports import ir, ir28, LATE   # noqa: F401  フィクスチャを使う
import ir_reports


def test_source_kind():
    assert ke.source_kind("insight-reporter://physical_ai/x") == "Insight Reporter のレポート"
    assert ke.source_kind("https://example.com/a") == "ニュース・Web の記事"
    assert ke.source_kind("/Users/x/work/obsidian/oarai-obsidian/note.md") == "Obsidian のノート"
    assert ke.source_kind(None) == "その他の知識"


def test_knowledge_search_states(db_path, monkeypatch):
    monkeypatch.setattr(ke, "_category_projects", lambda: {})
    empty = jarvis_mcp.call_tool("knowledge_search", {"query": "存在しない語"}, "sess_x")["content"][0]["text"]
    assert empty.startswith("状態: 検索で該当なし") and "データがないとは限らない" in empty
    db.insert_node("Knowledge", category="news", title="白波荘の駐車場", content="白波荘には駐車場がある。",
                   url="https://example.com/a")
    found = jarvis_mcp.call_tool("knowledge_search", {"query": "白波荘"}, "sess_x")["content"][0]["text"]
    assert found.startswith("状態: 見つかった") and "出典: ニュース・Web の記事、取り込んだ日 " in found


def test_news_missing_day_reason(db_path, tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DAILY_DIR", str(tmp_path / "daily"))
    today = datetime(2026, 11, 29, 9, 0)
    daily_runs.record(today.replace(hour=6), today.replace(hour=6, minute=5), True, "x")
    text = news_rank.digest("昨日のニュースは？", now=today)
    assert "その日は日次処理が動いていません" in text
    daily_runs.record(today - timedelta(days=1), today - timedelta(days=1), True, "x")
    assert "動いていません" not in news_rank.digest("昨日のニュースは？", now=today)


def test_jarvis_status_has_freshness(db_path, tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DAILY_DIR", str(tmp_path / "daily"))
    text = jarvis_mcp.call_tool("jarvis_status", {}, "sess_x")["content"][0]["text"]
    assert "## データの鮮度（いま調べた値）" in text and "日次処理" in text and "ニュースのいちばん新しい取り込んだ日" in text


def test_insight_report_previous_run_and_header(ir28):
    text = ir_reports.tool_answer("ピアノ教室の前の回")
    assert text.startswith("出典: Insight Reporter") and "状態: 見つかった" in text
    lines = text.splitlines()
    assert "11月20日（金）の回" in lines[1]                         # 最新（11/28）のひとつ前
    dated = ir_reports.tool_answer("ピアノ教室の11月28日の前の回").splitlines()[1]
    assert "11月20日（金）の回" in dated
    assert "11月28日（土）の回" in ir_reports.tool_answer("ピアノ教室の11月28日のレポート").splitlines()[1]
    focus = {"kind": "piano_growth", "day": "2026-11-28"}
    message, chosen = ir_reports.answer("その前の回は？", LATE, focus)
    assert chosen == {"kind": "piano_growth", "day": "2026-11-20"}
