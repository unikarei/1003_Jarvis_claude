"""会話の評価（上位 spec §3.9 D、testing §49、T-3801）。

架空のデータ（ニュース・Insight Reporter のレポート・ノート・直前の会話。日付の抜けを含む）を一時フォルダに作り、
実際に失敗した言い換え・続きの流れを架空化した多ターンのシナリオを、本番と同じ orchestrator.handle で動かす。
採点は機械的（含むべき語・含んではいけない語）。発言ごとに、最初の文字までの時間・答えまでの時間・道具の回数・
LLM の呼び出しの回数（利用枠の見込み）を記録し、`rules` と `tools`（JARVIS_READ_ROUTING）を比べる。
本番の DB・会話の記憶・Vault・1004 のファイルには書かない（すべての保存先を一時フォルダに差し替え、終わる前に
記録の裏のスレッドを書き終える）。claude・codex は利用枠を使う（追加の料金はない）。

  python -m evaluation.dialog --mode rules --mode tools [--harness claude] [--only S01,S02] [--output-dir DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import tempfile
import time
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

SCENARIOS = Path(__file__).with_name("scenarios.json")
# どの答えにも含んではいけない（読み取りで言い直しを頼む、上位 spec §3.7 D・§3.9）
GLOBAL_MUST_NOT = [r"言っていただければ", r"言い直して", r"と言ってください"]
WEEKDAYS = "月火水木金土日"


def _md(d: date) -> str:
    return f"{d.month}月{d.day}日"


def fixture_dates(today: date) -> dict:
    """シナリオの日付（今日からの相対）。"""
    return {
        "today": today, "yesterday": today - timedelta(days=1), "gap_from": today - timedelta(days=4),
        "back5": today - timedelta(days=5), "back6": today - timedelta(days=6),
        "report_day": today - timedelta(days=1), "period_start": today - timedelta(days=8),
        "period_end": today - timedelta(days=2), "old_report_day": today - timedelta(days=22),
        "turbine_day": today - timedelta(days=9),
    }


# 架空のニュース（日付の鍵 → [(分類, 題名, 見出し, 点数, 理由, 要約)]）。昨日〜4 日前は取り込みなし（Mac の停止を模す）
NEWS = {
    "today": [("news", "Fictional Chip Co. unveils new AI accelerator", "架空チップ社が新しいAI向けチップを発表", 88,
               "AI計算の主要企業の大型発表", "架空チップ社が新しいAI向けチップを発表した。電力あたりの性能が2倍とされる。"),
              ("news", "AI startup Hoshizora raises funds", "星空AIが大型の資金調達", 71, "注目の新興企業の資金調達",
               "架空の新興企業の星空AIが資金を調達した。対話AIの開発を急ぐ。"),
              ("trading", "日経平均が架空の最高値", "日経平均が最高値を更新", 66, "市場全体の動き",
               "日経平均が最高値を更新した。半導体株が上げを主導した。"),
              ("news", "地方の小さなAI勉強会", "地方でAI勉強会", 28, "地域の小さな話題", "地方でAIの勉強会が開かれた。")],
    "back5": [("news", "Moonlight Labs CEO returns", "月光ラボのCEOが復帰", 91, "主要企業の経営者の交代",
               "架空の月光ラボで、前のCEOが取締役会の決定で復帰した。"),
              ("news", "架空クラウド社が買収を発表", "架空クラウド社が買収", 74, "大型の買収",
               "架空クラウド社が画像生成の企業を買収すると発表した。"),
              ("minpaku", "海辺の町で民泊の新しい規則", "海辺の町の民泊の規則", 55, "事業に関わる規則",
               "海辺の町で民泊の届け出の規則が変わる。")],
    "back6": [("news", "AI chip export pause", "AIチップの輸出を一時停止", 80, "供給網への影響",
               "ある国向けのAIチップの輸出が一時停止された。")],
}
REPORT_ITEMS = [("Agents redesign turbine blades with CAD", "エージェントがCADの寸法を千個以上扱い、ひずみを3割下げた。"),
                ("Coordinate-free transformer for flow", "座標を使わない流れの代理モデル。形の回転に強い。"),
                ("Benchmark of physical plausibility", "物理的なもっともらしさを測る評価の集まり。"),
                ("Surrogate model for twin rotors", "二重ロータの代理モデルで設計を早める。"),
                ("Turbulence modeling meets AI", "乱流のモデルとAIの関係を整理した論文。"),
                ("Self-improving real2sim loop", "現実と模擬を行き来して自分で良くなる仕組み。"),
                ("Physics-anchored world model", "運ぶ物を推し量る、物理に根ざした世界モデル。"),
                ("LLM agents select optimizers", "LLMのエージェントが最適化の方法を選ぶ。"),
                ("Fine-grained physical plausibility", "細かな物理のもっともらしさの評価。")]


def _news_node(category, title, summary, day: date, feed="架空ニュース"):
    import db
    kid = db.insert_node("Knowledge", category=category, title=title, content=summary,
                         url=f"https://example.invalid/{abs(hash(title))}")
    db._execute("UPDATE nodes SET created_at = ? WHERE id = ?", (f"{day.isoformat()}T06:00:00", kid))
    sid = db.insert_node("Source", category=category, title=title, content=summary,
                         url=f"https://example.invalid/{abs(hash(title))}", meta={"feed_name": feed})
    db.insert_edge(kid, sid, "derived_from")
    return kid


def build_fixture(root: Path, today: date) -> dict:
    """架空のデータを作る（一時フォルダの中だけ）。シナリオの答えの材料を返す。"""
    import daily_runs
    import db
    import ir_reports
    import news_rank
    from memory import store
    d = fixture_dates(today)
    scores = []
    for key, rows in NEWS.items():
        for category, title, headline, score, reason, summary in rows:
            kid = _news_node(category, title, summary, d[key])
            scores.append({"id": kid, "score": score, "reason": reason, "headline": headline})
    news_rank._append(scores)
    # 日次処理の記録: 昨日〜4 日前は動かなかった
    for back in range(10, -1, -1):
        day = today - timedelta(days=back)
        if 1 <= back <= 4:
            continue
        at = datetime.combine(day, datetime.min.time()).replace(hour=6)
        daily_runs.record(at, at + timedelta(minutes=5), True, "eval")
    # Insight Reporter（1004 の形のファイル）
    reports = root / "1004" / "reports"

    def put(rid, day, report):
        path = reports / rid / day.isoformat() / "report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    put("physical_ai", d["report_day"], {
        "report_id": "physical_ai", "name": "Physical AI Scan（タービン設計へのフィジカルAI応用スキャン）",
        "generated_at": f"{d['report_day'].isoformat()}T00:39:49+00:00",
        "period": {"start": d["period_start"].isoformat(), "end": d["period_end"].isoformat()},
        "overview": ["今週はCADを扱うエージェントが目立った。"],
        "items": [{"rank": i, "title": t, "source": "arXiv", "published_date": d["period_end"].isoformat(),
                   "url": f"https://example.invalid/paper{i}", "summary_points": [p], "why_it_matters": "設計の自動化に効く",
                   "reading_value": "今週の注目"} for i, (t, p) in enumerate(REPORT_ITEMS, 1)]})
    put("turbine_research", d["turbine_day"], {
        "report_id": "turbine_research", "name": "Turbine Research Scan（タービン技術リサーチスキャン）",
        "generated_at": f"{d['turbine_day'].isoformat()}T00:46:04+00:00",
        "period": {"start": (d["turbine_day"] - timedelta(days=7)).isoformat(),
                   "end": (d["turbine_day"] - timedelta(days=1)).isoformat()},
        "overview": ["冷却の研究が多かった。"],
        "items": [{"rank": 1, "title": "Film cooling prediction", "source": "Journal", "summary_points": ["膜冷却の予測"]}]})
    for day, clicks, views, change in ((d["report_day"], 98, 2309, "-10%"), (d["old_report_day"], 91, 2100, "+5%")):
        put("piano_growth", day, {
            "report_id": "piano_growth", "name": "ひばり音楽教室 週次集客レポート",
            "generated_at": f"{day.isoformat()}T00:39:58+00:00",
            "period": {"search_console": {"current": {"start": (day - timedelta(days=31)).isoformat(),
                                                      "end": (day - timedelta(days=3)).isoformat()}}},
            "summary": [f"検索クリック数は{clicks}件（前期間比{change}）、表示回数は{views}件でした。",
                        "サイトのセッション数は59件でした。"],
            "metrics": {"clicks": clicks, "impressions": views}, "recommendations": []})
    ir_reports.ingest_all()
    # 検索で古いものが上に来る罠（2026-11-29 の再現）: 古い独自のピアノのレポートの知識
    old = db.insert_node("Knowledge", category="piano", title="①ピアノ教室アクセス分析レポート（古い）",
                         content="ピアノ教室のアクセス分析。検索クリック数は91件、表示回数は2100件。")
    db._execute("UPDATE nodes SET created_at = ? WHERE id = ?", (f"{d['old_report_day'].isoformat()}T06:00:00", old))
    # Obsidian のノートにあたる知識（架空）
    db.insert_node("Knowledge", category="minpaku", title="海辺の宿の候補（Obsidian）",
                   content="海辺の宿の候補は白波荘と潮騒館。白波荘は駅から歩いて5分。", meta={"projects": ["oarai"]})
    # 1 分前に終わった直前の会話（要約なし）
    sid = f"sess_{today:%Y%m%d}_000000_e7a1"     # 会話 ID の形（store._ID）に合わせる
    for speaker, text in (("owner", "ひばり音楽教室の体験レッスン、来週の土曜の午前に入れたよ"),
                          ("ai", "承知しました。来週の土曜の午前に体験レッスンですね。"),
                          ("owner", "当日までに楽譜を三冊そろえておきたい"),
                          ("ai", "楽譜を三冊ですね。準備しておきましょう。")):
        store.log_turn(sid, "web", speaker, text)
    store.end_session(sid)
    store.flush()
    values = {k: _md(v) for k, v in d.items()}
    values.update({f"{k}_d": str(v.day) for k, v in d.items()})
    return values | {"today_iso": today.isoformat()}


@contextmanager
def isolated(root: Path, harness: str, routing: str):
    """すべての保存先を一時フォルダに差し替える（本番に書かない）。道具の初回承認は一時の承認ファイルで済ませる。"""
    import config
    import db
    import registry
    import skills
    import tool_consent
    root = root.resolve()
    paths = {"DB_PATH": root / "jarvis.db", "MEMORY_DIR": root / "memory", "VAULT_ROOT": root / "vaults",
             "CKC_DATA_DIR": root / "ckc", "LATENCY_LOG": root / "latency.jsonl", "REGISTRY_JSON": root / "registry.json",
             "SKILLS_JSON": root / "skills.json", "NEWS_DIR": root / "news", "INSIGHT_REPORTER_DIR": root / "1004"}
    for key in ("VAULT_ROOT", "CKC_DATA_DIR", "NEWS_DIR"):
        paths[key].mkdir(parents=True, exist_ok=True)
    paths["REGISTRY_JSON"].write_text(json.dumps({"projects": {}, "resources": {}}), encoding="utf-8")
    for source in (Path(config.SKILLS_JSON), Path(config.BASE_DIR).parent.parent / "jarvis-skills" / "generated" / "skills.json"):
        if source.exists():                # worktree では既定の場所が .worktrees の下を指すため、ワークスペースのものも探す
            shutil.copy(source, paths["SKILLS_JSON"])
            break
    consent = root / "tool-consent.json"
    consent.write_text(json.dumps({"schema": 1, "tools": dict(tool_consent.VERSIONS)}), encoding="utf-8")
    env = {"JARVIS_" + key: str(value) for key, value in paths.items() if key != "INSIGHT_REPORTER_DIR"}
    env.update(JARVIS_MEMORY="1", JARVIS_HARNESS=harness, JARVIS_READ_ROUTING=routing, JARVIS_CAPTURE_ON_END="0",
               JARVIS_DAILY_DIR=str(root / "daily"), JARVIS_TOOL_CONSENT_PATH=str(consent), JARVIS_WEB_SEARCH="0")
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, env))
        for key, value in paths.items():
            stack.enter_context(patch.object(config, key, value))
        stack.enter_context(patch.object(config, "MEMORY_ENABLED", True))
        stack.enter_context(patch.object(config, "HARNESS", harness))
        stack.enter_context(patch.object(config, "WEB_SEARCH", False))
        if hasattr(config, "READ_ROUTING"):
            stack.enter_context(patch.object(config, "READ_ROUTING", routing))
        stack.enter_context(patch.object(db, "DB_PATH", paths["DB_PATH"]))
        stack.enter_context(patch.object(tool_consent, "PATH", consent))
        stack.enter_context(patch.object(registry, "_cache", None))
        stack.enter_context(patch.object(registry, "_loaded", False))
        stack.enter_context(patch.object(skills, "_cache", None))
        db.init_db()
        try:
            yield paths
        finally:
            from memory import store
            store.flush()


def check(turn: dict, text: str, values: dict) -> dict:
    """含むべき語（must_all・must_any）と含んではいけない語（must_not と共通）で採点する。{値} はシナリオの日付など。"""
    fill = lambda pattern: pattern.format(**values)
    t = text or ""
    missing = [p for p in turn.get("must_all", []) if not re.search(fill(p), t)]
    any_ok = not turn.get("must_any") or any(re.search(fill(p), t) for p in turn["must_any"])
    banned = [p for p in GLOBAL_MUST_NOT + turn.get("must_not", []) if re.search(fill(p), t)]
    return {"passed": bool(t.strip()) and not missing and any_ok and not banned,
            "missing": missing, "any_ok": any_ok, "banned": banned}


def run_scenario(item: dict, harness: str, routing: str) -> dict:
    import harness_session
    import orchestrator
    from ckc.models import Speaker
    rows = []
    with tempfile.TemporaryDirectory(prefix="jarvis-dialog-eval-") as temporary:
        root = Path(temporary)
        with isolated(root, harness, routing):
            values = build_fixture(root, date.today())
            ctx = orchestrator.Context(terminal=False, voice=True, channel="web", harness=harness)
            ctx.review = lambda *a, **k: "n"
            try:
                for index, turn in enumerate(item["turns"], 1):
                    first = {"at": None}
                    started = time.perf_counter()

                    def stream(chunk, first=first, started=started):
                        if first["at"] is None and chunk.strip():
                            first["at"] = time.perf_counter() - started
                    ctx.stream = stream
                    tool_at = {"at": None}

                    def on_tool(name, tool_at=tool_at, started=started):
                        if tool_at["at"] is None:
                            tool_at["at"] = time.perf_counter() - started
                    ctx.on_tool = on_tool
                    error, text, skill, tools = None, "", "", []
                    say = turn["say"].format(**values)
                    try:
                        outcome = orchestrator.handle(say, ctx, ask=lambda *a, **k: "n")
                        text, skill, tools = outcome.text, outcome.skill, list(ctx.llm_tools or [])
                        error = outcome.error
                    except Exception as failure:  # noqa: BLE001  評価は続ける
                        error = f"{type(failure).__name__}: {failure}"
                    total = time.perf_counter() - started
                    ctx.stream = None
                    result = check(turn, text, values)
                    llm_calls = (1 + len(tools)) if getattr(ctx, "llm_info", None) else 0   # 会話のモデルの往復の数
                    rows.append({"turn": index, "say": say, "kind": turn.get("kind", item.get("kind", "")),
                                 "answer": text, "skill": skill, "tools": tools, "error": error,
                                 "first_text_seconds": round(first["at"], 2) if first["at"] is not None else None,
                                 # 最初の声: 道具を使うときの一言（voice.web の ACK_AFTER 秒を過ぎていれば）か最初の文字
                                 "first_voice_seconds": _first_voice(first["at"], tool_at["at"], total),
                                 "total_seconds": round(total, 2), "llm_calls": llm_calls, **result})
                    orchestrator.add_turn(ctx, Speaker.OWNER, say)
                    if text:
                        orchestrator.add_turn(ctx, Speaker.AI, text)
            finally:
                harness_session.close(ctx.session_id)
    return {"id": item["id"], "title": item["title"], "split": item.get("split", ""), "routing": routing, "harness": harness,
            "passed": all(r["passed"] for r in rows), "turns": rows}


def _first_voice(first_text, tool_at, total):
    from voice.web.session import ACK_AFTER
    candidates = [v for v in (first_text, tool_at if tool_at is not None and tool_at >= ACK_AFTER else None) if v is not None]
    return round(min(candidates), 2) if candidates else round(total, 2)


def summarize(results: list[dict]) -> dict:
    out = {}
    groups = [(routing, None) for routing in sorted({r["routing"] for r in results})]
    groups += [(routing, split) for routing in sorted({r["routing"] for r in results})
               for split in sorted({r.get("split", "") for r in results}) if split]
    for routing, split in groups:
        chosen = [r for r in results if r["routing"] == routing and (split is None or r.get("split") == split)]
        turns = [t for r in chosen for t in r["turns"]]
        kinds = {}
        for t in turns:
            kinds.setdefault(t["kind"] or "-", []).append(t)

        def med(rows, key):
            values = [r[key] for r in rows if r.get(key) is not None]
            return round(statistics.median(values), 2) if values else None
        out[routing if split is None else f"{routing}/{split}"] = {
            "turns": len(turns), "passed": sum(t["passed"] for t in turns),
            "scenarios": len(chosen), "scenarios_passed": sum(1 for r in chosen if r["passed"]),
            "median_total": med(turns, "total_seconds"), "median_first_text": med(turns, "first_text_seconds"),
            "median_first_voice": med(turns, "first_voice_seconds"),
            "llm_calls": sum(t["llm_calls"] for t in turns), "tool_calls": sum(len(t["tools"]) for t in turns),
            "by_kind": {k: {"turns": len(v), "passed": sum(t["passed"] for t in v), "median_total": med(v, "total_seconds")}
                        for k, v in sorted(kinds.items())},
        }
    return out


def write(results: list[dict], output: Path, label: str) -> tuple[Path, Path]:
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    summary = summarize(results)
    js = output / f"{stamp}-{label}-dialog.json"
    js.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# 会話の評価 {stamp}（{label}）", "",
             "|方式|発言の合格|シナリオの合格|答えまで（中央値）|最初の文字まで（中央値）|最初の声まで（中央値）|LLM の呼び出し|道具|",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for routing, s in summary.items():
        lines.append(f"|{routing}|{s['passed']}/{s['turns']}|{s['scenarios_passed']}/{s['scenarios']}|{s['median_total']} 秒|"
                     f"{s['median_first_text']} 秒|{s.get('median_first_voice')} 秒|{s['llm_calls']}|{s['tool_calls']}|")
    for routing, s in summary.items():
        lines += ["", f"## {routing} の種類ごと", "", "|種類|合格|答えまで（中央値）|", "|---|---:|---:|"]
        lines += [f"|{k}|{v['passed']}/{v['turns']}|{v['median_total']} 秒|" for k, v in s["by_kind"].items()]
    lines += ["", "## 不合格の発言", ""]
    for r in results:
        for t in r["turns"]:
            if not t["passed"]:
                lines.append(f"- [{r['routing']}] {r['id']} {r['title']} / {t['turn']}: 「{t['say']}」 → {t['skill']} "
                             f"道具 {t['tools']} 足りない {t['missing']} 当てはまらない {not t['any_ok']} 禁止 {t['banned']} "
                             f"エラー {t['error']}\n  - 答え: {(t['answer'] or '').replace(chr(10), ' ')[:240]}")
    md = output / f"{stamp}-{label}-dialog.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return js, md


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="会話の評価（架空のデータ・多ターン、spec §3.9 D）")
    p.add_argument("--mode", action="append", choices=("rules", "tools", "hybrid"), help="振り分けの方式（複数可、既定は rules と tools）")
    p.add_argument("--harness", default="claude", choices=("claude", "codex", "ollama"))
    p.add_argument("--only", help="シナリオの ID（, 区切り）")
    p.add_argument("--split", choices=("tuned", "heldout", "heldout2"), help="シナリオの組（tuned: 規則を直した言い方、heldout: 言い換え）")
    p.add_argument("--label", default="run")
    p.add_argument("--output-dir", default="data/eval/dialog")
    args = p.parse_args(argv)
    items = json.loads(SCENARIOS.read_text(encoding="utf-8"))["scenarios"]
    if args.split:
        items = [i for i in items if i.get("split") == args.split]
    if args.only:
        wanted = set(args.only.split(","))
        items = [i for i in items if i["id"] in wanted]
    results = []
    for routing in args.mode or ["rules", "tools"]:
        for item in items:
            print(f"評価中: {routing} {item['id']} {item['title']}", flush=True)
            results.append(run_scenario(item, args.harness, routing))
    for path in write(results, Path(args.output_dir), args.label):
        print(path)
    return 0
