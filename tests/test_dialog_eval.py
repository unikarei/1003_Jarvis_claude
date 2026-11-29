"""会話の評価の仕組み（T-3801、ワークスペースの testing §49）。偽の handle で、隔離・採点・集計を確かめる。"""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import config
import db
import orchestrator
from evaluation.dialog import runner


def test_scenarios_have_no_personal_information():
    text = runner.SCENARIOS.read_text(encoding="utf-8")
    data = json.loads(text)
    assert len(data["scenarios"]) >= 12 and all(s["turns"] for s in data["scenarios"])
    for banned in ("大洗", "成田町", "小野", "5,500", "5500万", "@", "OniPiano"):     # 実名・住所・金額・連絡先
        assert banned not in text


def test_check_patterns_and_global_ban():
    values = {"report_day": "11月28日"}
    assert runner.check({"must_any": ["{report_day}"]}, "11月28日の回です", values)["passed"]
    assert not runner.check({"must_any": ["x"]}, "「今日の主要なニュースは？」と言っていただければ", values)["passed"]
    assert not runner.check({"must_all": ["98"]}, "クリックは91件", values)["passed"]
    assert not runner.check({}, "", values)["passed"]


def test_run_writes_only_inside_the_temporary_folder(monkeypatch, tmp_path):
    seen = {}

    def fake_handle(text, ctx, ask=None):
        seen.setdefault("db", str(db.DB_PATH))
        seen.setdefault("reports", str(config.INSIGHT_REPORTER_DIR))
        ctx.stream("答え")
        orchestrator.add_turn(ctx, "owner", "記録")      # 記録の裏のスレッドも一時フォルダに書き終える
        return SimpleNamespace(text="架空チップ社が新しいAI向けチップを発表", skill="news-digest", error=None)
    monkeypatch.setattr(orchestrator, "handle", fake_handle)
    production = [Path(config.DB_PATH), Path(config.MEMORY_DIR), Path(config.NEWS_DIR)]
    before = {p: (p.exists(), p.stat().st_mtime_ns if p.exists() else None) for p in production}
    item = {"id": "T", "title": "試験", "turns": [{"say": "最新のAIのニュース", "must_any": ["架空チップ社"]}]}
    result = runner.run_scenario(item, "ollama", "rules")
    assert result["passed"] and result["turns"][0]["first_text_seconds"] is not None
    assert "jarvis-dialog-eval-" in seen["db"] and "jarvis-dialog-eval-" in seen["reports"]
    assert before == {p: (p.exists(), p.stat().st_mtime_ns if p.exists() else None) for p in production}


def test_fixture_has_gaps_and_reports(monkeypatch, tmp_path):
    from datetime import date
    import news_rank
    import ir_reports
    with runner.isolated(tmp_path, "ollama", "rules"):
        values = runner.build_fixture(tmp_path, date(2026, 11, 29))
        counts = news_rank.day_counts(date(2026, 11, 20), date(2026, 11, 29))
        assert counts.get("2026-11-29") == 4 and not counts.get("2026-11-28") and counts.get("2026-11-24") == 3
        assert ir_reports.digest("ピアノ教室どうなってる", date(2026, 11, 29)).count("2309") == 1
        assert values["report_day"] == "11月28日" and values["back5_d"] == "24"


def test_summary_and_markdown(tmp_path):
    turn = {"turn": 1, "say": "s", "kind": "news", "answer": "a", "skill": "x", "tools": ["news_top"], "error": None,
            "first_text_seconds": 1.0, "first_voice_seconds": 1.0, "total_seconds": 3.0, "llm_calls": 2, "passed": True, "missing": [],
            "any_ok": True, "banned": []}
    results = [{"id": "S", "title": "t", "routing": "tools", "harness": "claude", "passed": True, "turns": [turn]}]
    js, md = runner.write(results, tmp_path, "x")
    summary = json.loads(js.read_text(encoding="utf-8"))["summary"]["tools"]
    assert summary["passed"] == 1 and summary["llm_calls"] == 2 and summary["tool_calls"] == 1
    assert "|tools|1/1|1/1|3.0 秒|1.0 秒|1.0 秒|2|1|" in md.read_text(encoding="utf-8")
    assert runner._first_voice(4.0, 1.5, 6.0) == 1.5 and runner._first_voice(4.0, 0.5, 6.0) == 4.0   # 1 秒未満の道具は一言なし
    assert runner._first_voice(None, None, 6.0) == 6.0
