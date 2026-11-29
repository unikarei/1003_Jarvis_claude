"""対象があいまいなときに聞き返す（T-3602、ワークスペースの testing §40）。一時 DB・一時の 1004 の reports。"""
import json
from datetime import date

import pytest

import clarify
import config
import llm
import news_rank
import orchestrator as orc
import prompts
import skills

R1003 = "repo-1003-jarvis-claude"


def _report(rid, generated, start, end, items=3):
    return {"report_id": rid, "name": {"physical_ai": "Physical AI Scan（試験）",
                                       "turbine_research": "Turbine Scan（試験）"}.get(rid, rid),
            "generated_at": generated, "period": {"start": start, "end": end}, "overview": ["概要"],
            "items": [{"rank": i, "title": f"Article {i}", "source": "arXiv", "published_date": end,
                       "summary_points": [f"要点{i}"]} for i in range(1, items + 1)]}


@pytest.fixture
def reports(tmp_path, monkeypatch):
    root = tmp_path / "1004"
    monkeypatch.setattr(config, "INSIGHT_REPORTER_DIR", root)

    def put(rid, day, report):
        path = root / "reports" / rid / day / "report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    put("physical_ai", "2026-11-28", _report("physical_ai", "2026-11-28T00:39:49+00:00", "2026-11-21", "2026-11-27"))
    put("turbine_research", "2026-11-20", _report("turbine_research", "2026-11-20T00:46:04+00:00", "2026-11-13", "2026-11-19"))
    put("piano_growth", "2026-11-28", {"report_id": "piano_growth", "name": "小野ピアノ音楽教室 週次集客レポート",
                                       "generated_at": "2026-11-28T00:39:58+00:00",
                                       "period": {"search_console": {"current": {"start": "2026-10-28", "end": "2026-11-25"}}},
                                       "summary": ["表示回数は2309件でした。"], "metrics": {"clicks": 98}})
    monkeypatch.setattr(news_rank, "latest_day", lambda before: date(2026, 11, 24))
    return put


@pytest.fixture
def index(tmp_path, monkeypatch):
    def s(desc, inputs=None):
        return {"description": desc, "status": "active", "permission": "read", "entry": {"repo": R1003, "function": "x"},
                "inputs": inputs or {}, "phrases": []}
    path = tmp_path / "skills.json"
    path.write_text(json.dumps({"skills": {
        "knowledge-answer": s("答える", {"question": {"type": "string", "required": True}}),
        "general-chat": s("話す", {"question": {"type": "string", "required": True}}),
        "report-digest": s("レポート"), "news-digest": s("ニュース"), "clarify-target": s("聞き返し"),
    }}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("JARVIS_SKILLS_JSON", str(path))
    skills.reset_cache()
    yield
    skills.reset_cache()


@pytest.fixture
def no_llm(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("LLM を呼ばない")
    monkeypatch.setattr(llm, "complete", refuse)
    monkeypatch.setattr(orc, "run_with_harnesses", refuse)


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(orc, "clock", lambda: now[0])
    return now


@pytest.mark.parametrize("text", ["最新のレポートどうなってる?", "新しいアップデートある?",
                                  "わかったわかった。あの11月28日に最新レポート出てるじゃん。だったらそれちょっと…読み込んでみて。"])
def test_needs_target(text):
    assert clarify.needs_target(text)


@pytest.mark.parametrize("text", ["ピアノ教室の最新レポート", "最新のニュースは?", "最新のiPhoneはどうなってる?",
                                  "レポートを保存して", "新しいスマホ買った", "最近どう?", "最新の補助金どうなってる?"])
def test_does_not_need_target(text):
    assert not clarify.needs_target(text)


def test_candidates_question_and_resolve(reports):
    kinds = clarify.candidates(date(2026, 11, 29))
    assert kinds == ["piano_growth", "physical_ai", "news", "turbine_research"]     # 新しい順（同じ日は runs の順）
    q = clarify.question(["piano_growth", "physical_ai", "news"])
    assert q == "ピアノ教室の集客レポートの件ですか？ それともPhysical AI Scan、ニュースのどれかですか？"
    k = ["piano_growth", "physical_ai", "turbine_research", "news"]
    assert [clarify.resolve(a, k) for a in ("はい", "そうそう", "フィジカルの方", "ニュース", "2つ目", "最後の", "タービン")] == [
        "piano_growth", "piano_growth", "physical_ai", "news", "physical_ai", "news", "turbine_research"]
    assert clarify.resolve("いや違う", k) is None and clarify.resolve("天気は?", k) is None


def test_asks_then_answers_with_the_chosen_target(index, reports, no_llm, clock):
    ctx = orc.Context()
    out = orc.handle("最新のレポートどうなってる?", ctx)
    assert out.skill == "clarify-target"
    assert out.text == "ピアノ教室の集客レポートの件ですか？ それともPhysical AI Scan、ニュース、タービンの研究スキャンのどれかですか？"
    assert ctx.pending is not None and ctx.pending.skill == "clarify-target"
    out = orc.handle("フィジカルの方", ctx)
    assert (out.skill, out.method) == ("report-digest", "clarify")
    assert out.text.startswith("Physical AI Scan（試験）、11月28日（土）の回")
    assert ctx.pending is None and ctx.focus["kind"] == "physical_ai"


def test_affirmative_answer_picks_first_and_news(index, reports, no_llm, clock, monkeypatch):
    monkeypatch.setattr(clarify, "candidates", lambda today=None: ["news", "piano_growth"])
    seen = []
    monkeypatch.setattr(news_rank, "digest", lambda text, now=None: seen.append(text) or "ニュースの答え")
    ctx = orc.Context()
    assert orc.handle("新しいアップデートある?", ctx).text == "ニュースの件ですか？ それともピアノ教室の集客レポートのどれかですか？"
    out = orc.handle("うん", ctx)
    assert out.skill == "news-digest" and out.text == "ニュースの答え" and seen == ["ニュース 新しいアップデートある?"]
    assert ctx.focus["kind"] == "news"


def test_unrelated_or_late_answer_is_routed_normally(index, reports, no_llm, clock, monkeypatch):
    monkeypatch.setattr(orc, "route", lambda text, ctx, use_llm=None: orc.Route("news-digest", {}, "rule"))
    monkeypatch.setattr(news_rank, "digest", lambda text, now=None: "普通に答えた")
    ctx = orc.Context()
    ctx.pending = orc.Pending("clarify-target", {"text": "最新のレポートどうなってる?", "kinds": ["piano_growth"]}, clock[0])
    out = orc.handle("天気は?", ctx)                       # 候補に当たらない → 普通に振り分ける
    assert out.text == "普通に答えた" and ctx.pending is None
    ctx.pending = orc.Pending("clarify-target", {"text": "最新のレポートどうなってる?", "kinds": ["piano_growth"]}, clock[0])
    clock[0] += clarify.PENDING_SECONDS + 1               # 2 分を過ぎた「はい」も普通に振り分ける
    out = orc.handle("はい", ctx)
    assert out.text == "普通に答えた" and ctx.pending is None


def test_recent_focus_answers_without_asking(index, reports, no_llm, clock):
    ctx = orc.Context()
    first = orc.handle("あ、そうだね。じゃあまずピアノ教室どうなってる?", ctx)
    assert first.skill == "report-digest" and ctx.focus["kind"] == "piano_growth"
    text = "わかったわかった。あの11月28日に最新レポート出てるじゃん。だったらそれちょっと…読み込んでみて。"
    out = orc.handle(text, ctx)
    assert (out.skill, out.method) == ("report-digest", "context")
    assert out.text.startswith("小野ピアノ音楽教室 週次集客レポート、11月28日（土）の回") and ctx.pending is None
    clock[0] += orc.FOCUS_SECONDS + 1                     # 5 分を過ぎたら聞き返す
    assert orc.handle(text, ctx).skill == "clarify-target"


def test_named_request_is_not_asked(index, reports, no_llm, clock):
    out = orc.handle("ピアノ教室の最新レポート", orc.Context())
    assert out.skill == "report-digest"


def test_prompt_has_clarify_rule():
    assert "「〇〇の件ですか？」と 1 回だけ短く聞き返す" in prompts.PERSONA
