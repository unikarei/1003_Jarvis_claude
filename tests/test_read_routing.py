"""読み取りは道具で（T-3803、ワークスペースの testing §51）。"""
import json

import pytest

import config
import knowledge_engine as ke
import orchestrator as orc
import prompts
import skills

R1003 = "repo-1003-jarvis-claude"


@pytest.fixture
def index(tmp_path, monkeypatch):
    def s(desc, phrases=(), inputs=None, permission="read"):
        return {"description": desc, "status": "active", "permission": permission,
                "entry": {"repo": R1003, "function": "x"}, "inputs": inputs or {}, "phrases": list(phrases)}
    q = {"question": {"type": "string", "required": True}}
    path = tmp_path / "skills.json"
    path.write_text(json.dumps({"skills": {
        "knowledge-answer": s("答える", inputs=q), "general-chat": s("話す", inputs=q),
        "report-digest": s("レポート"), "news-digest": s("ニュース"), "clarify-target": s("聞き返し"),
        "knowledge-stats": s("件数"), "obsidian-note": s("ノート", ["Obsidian"], permission="local_write"),
        "control-center": s("管理画面", ["管理画面を開いて"], permission="local_write"),
    }}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("JARVIS_SKILLS_JSON", str(path))
    skills.reset_cache()
    yield
    skills.reset_cache()


def ctx(harness="claude"):
    return orc.Context(harness=harness)


READ = ["最新のAIのニュースを教えて", "ピアノ教室どうなってる？", "最新のレポートどうなってる？", "ナレッジの接続状況"]


@pytest.mark.parametrize("text", READ)
def test_tools_mode_sends_read_requests_to_the_model(index, monkeypatch, text):
    monkeypatch.setenv("JARVIS_READ_ROUTING", "tools")
    r = orc.route(text, ctx("claude"))
    assert r.skill in ("general-chat", "knowledge-answer")


@pytest.mark.parametrize("text", READ)
def test_rules_mode_and_no_tools_keep_rules(index, monkeypatch, text):
    monkeypatch.setenv("JARVIS_READ_ROUTING", "rules")
    rules = orc.route(text, ctx("claude")).skill
    assert rules not in ("general-chat", "knowledge-answer")
    monkeypatch.setenv("JARVIS_READ_ROUTING", "tools")
    assert orc.route(text, ctx("ollama")).skill == rules                    # 道具のない Ollama は規則
    monkeypatch.setattr(config, "HARNESS_TOOLS", False)
    assert orc.route(text, ctx("claude")).skill == rules                    # 道具を出さない設定も規則


def test_hybrid_keeps_direct_rules_and_sends_context_to_the_model(index, monkeypatch):
    monkeypatch.setenv("JARVIS_READ_ROUTING", "hybrid")
    c = ctx("claude")
    assert orc.route("ピアノ教室どうなってる？", c).skill == "report-digest"
    orc.set_focus(c, "physical_ai", "2026-11-28")
    assert orc.route("2件目は?", c).skill in ("general-chat", "knowledge-answer")    # 続きは会話のモデル
    assert orc.route("最新のレポートどうなってる？", c).skill in ("general-chat", "knowledge-answer")


@pytest.mark.parametrize("mode", ["rules", "tools", "hybrid"])
def test_write_skills_are_unchanged(index, monkeypatch, mode):
    monkeypatch.setenv("JARVIS_READ_ROUTING", mode)
    assert orc.route("Obsidianの海辺の宿メモに駐車場ありって追加して", ctx("claude")).skill == "obsidian-note"
    assert orc.route("管理画面を開いて", ctx("claude")).skill == "control-center"


def test_presearch_context_has_dates_and_kinds(db_path, monkeypatch):
    import db
    monkeypatch.setattr(ke, "_category_projects", lambda: {})
    db.insert_node("Knowledge", category="news", title="白波荘の駐車場", content="白波荘には駐車場がある。",
                   url="https://example.com/a")
    _, context, hits = ke.prepare("白波荘")
    assert context.startswith(ke.CONTEXT_NOTE) and "出典: ニュース・Web の記事、取り込んだ日 " in context
    assert "道具は必要なときだけ使う" in prompts.TOOLS_GUIDE and "会話から対象" in prompts.TOOLS_GUIDE
