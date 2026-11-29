"""Insight Reporter（1004）のレポートを会話で使う（上位 spec §3.6、ADR-0044、T-3401）。

- 取り込み: 1004 の reports/<id>/<日付>/report.json のうち、記事の一覧（items）を持つ調査のレポートを、過去の分も
  jarvis.db に取り込む。レポート 1 回分のまとめと、記事 1 件ずつを知識にする。1004 のファイルは読むだけ。
  同じレポートは重ねない（出典の URL insight-reporter://<id>/<generated_at>、記事は #<順位>）。
- 答え（スキル report-digest）: レポートの一覧、1 回分の概要と記事の題名を、1004 のファイルから読んで答える。
  LLM を呼ばない。ピアノ教室（数値のレポート）の取り込みは ingest_insight_reporter.py のまま。

  python ir_reports.py ingest            過去の分も含めて取り込む
  python ir_reports.py show [発言]       答えを表示する（例: "11月20日のフィジカルAIスキャンの題目を全部"）
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

import config

SKILL = "report-digest"
CATEGORY = config.CATEGORY_MANUFACTURING
# report_id → (呼び名, 発言の中の言い方, Registry のプロジェクト)
REPORTS = {
    "physical_ai": ("Physical AI Scan（タービン設計へのフィジカル AI 応用）", r"フィジカル|フィジタル|physical", "physical-ai"),
    "turbine_research": ("タービンの研究スキャン", r"タービン|turbine", "turbine-research"),
    "piano_growth": ("ピアノ教室の集客レポート", r"ピアノ|集客|piano", "piano"),
}
WEEKDAYS = "月火水木金土日"


def reports_dir() -> Path:
    return Path(config.INSIGHT_REPORTER_DIR) / "reports"


def runs(report_id: str | None = None) -> list[dict]:
    """レポートの回（日付の新しい順）。[{report_id, day, path, report}]。壊れたファイルは飛ばす。"""
    out = []
    root = reports_dir()
    ids = [report_id] if report_id else sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    for rid in ids:
        for path in (root / rid).glob("*/report.json"):
            try:
                day = date.fromisoformat(path.parent.name)
                report = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(report, dict):
                out.append({"report_id": rid, "day": day, "path": path, "report": report})
    return sorted(out, key=lambda r: (r["day"], r["report_id"]), reverse=True)


def _is_research(report: dict) -> bool:
    return isinstance(report.get("items"), list) and bool(report["items"])


def _name(rid: str, report: dict) -> str:
    return report.get("name") or REPORTS.get(rid, (rid,))[0]


def _period(report: dict) -> str:
    """対象の期間。調査は {start, end}、ピアノ教室は {search_console: {current: {start, end}}}。"""
    p = report.get("period") or {}
    if isinstance(p.get("search_console"), dict):
        p = p["search_console"].get("current") or {}
    return f"{p['start']}〜{p['end']}" if p.get("start") and p.get("end") else "不明"


# ---------------------------------------------------------------- 取り込み

def _summary_text(run: dict) -> str:
    r = run["report"]
    lines = [f"# {_name(run['report_id'], r)}（{run['day']}、対象 {_period(r)}、出典: Insight Reporter）", ""]
    if r.get("overview"):
        lines += ["## 概要", *[f"- {x}" for x in r["overview"]], ""]
    for section in r.get("closing_sections") or []:
        if isinstance(section, dict):
            lines += [f"## {section.get('heading', '')}", *[f"- {x}" for x in section.get("lines") or []], ""]
    lines.append(f"## 記事（{len(r['items'])} 件）")
    lines += [f"{item.get('rank', i)}. {item.get('title', '')}（{item.get('source', '')}、{item.get('published_date', '')}）"
              for i, item in enumerate(r["items"], 1)]
    if r.get("warnings"):
        lines += ["", "## 注意", *[f"- {x}" for x in r["warnings"]]]
    return "\n".join(lines).strip()


def _item_text(run: dict, item: dict) -> str:
    r = run["report"]
    lines = [f"# {item.get('title', '')}",
             f"（{_name(run['report_id'], r)} {run['day']} の {item.get('rank', '?')} 位、出典: Insight Reporter）",
             f"- 出典: {item.get('source', '')}", f"- 公開: {item.get('published_date', '')}", f"- URL: {item.get('url', '')}"]
    if item.get("summary_points"):
        lines += ["## 要点", *[f"- {x}" for x in item["summary_points"]]]
    for key, label in (("why_it_matters", "なぜ重要か"), ("application_hint", "応用のヒント"),
                       ("caution", "注意"), ("reading_value", "読む価値")):
        if item.get(key):
            lines += [f"## {label}", str(item[key])]
    return "\n".join(lines)


def _upsert(url: str, title: str, text: str, source_id: str, project: str) -> str:
    """出典の URL の知識がなければ作り、中身が違えば更新する。'new' / 'updated' / 'same'。"""
    from db import find_knowledge_by_url, insert_edge, insert_node, update_node_content
    existing = find_knowledge_by_url(url)
    if existing is None:
        kid = insert_node("Knowledge", category=CATEGORY, title=title, content=text, url=url, meta={"projects": [project]})
        insert_edge(kid, source_id, "derived_from")
        return "new"
    if existing["content"] != text:
        update_node_content(existing["id"], text)
        return "updated"
    return "same"


def ingest_all() -> dict[str, int]:
    """調査のレポートを過去の分も取り込む。{new, updated, same}（知識の件数）。"""
    from db import find_source_by_url, insert_node, update_node_content
    counts = {"new": 0, "updated": 0, "same": 0}
    for run in runs():
        report = run["report"]
        if not _is_research(report) or not report.get("generated_at"):
            continue
        rid = run["report_id"]
        project = REPORTS.get(rid, ("", "", rid))[2]
        base = f"insight-reporter://{rid}/{report['generated_at']}"
        raw = json.dumps(report, ensure_ascii=False)
        source = find_source_by_url(base)
        if source is None:
            source_id = insert_node("Source", category=CATEGORY, title=f"{_name(rid, report)}（Insight Reporter）",
                                    content=raw, url=base)
        else:
            source_id = source["id"]
            if source["content"] != raw:
                update_node_content(source_id, raw)
        title = f"{_name(rid, report)} {run['day']}（対象 {_period(report)}、出典: Insight Reporter）"
        counts[_upsert(base, title, _summary_text(run), source_id, project)] += 1
        for i, item in enumerate(report["items"], 1):
            rank = item.get("rank", i)
            item_title = f"{item.get('title', '')}（{_name(rid, report)} {run['day']} の {rank} 位）"
            counts[_upsert(f"{base}#{rank}", item_title, _item_text(run, item), source_id, project)] += 1
    return counts


# ---------------------------------------------------------------- 発言の判定と答え（report-digest）

_IR = r"インサイト(?:レポート|レポーター|リポート)|insight ?report|フィジカルaiスキャン|フィジタルaiスキャン|physical ?ai ?scan|研究スキャン"
_ASK = r"一覧|題目|題名|タイトル|見出し|まとめ|中身|内容|何件|件数|どんな|ダイジェスト|並べて|全部|最新|教えて|見せて|ある[?？]?$|あった"
_FILLER = (r"の|は|を|が|って|て|で|に|と|な|も|か|よ|ね|だけ|全部|ぜんぶ|すべて|一覧|題目|題名|タイトル|見出し|まとめ|中身|内容|"
           r"何件|件数|どんな|ダイジェスト|並べて|並べ|みて|最新|今週|先週|前回|教えて|見せて|ある|あった|ください|くれる|"
           r"書かれて|書いて|いる|いた|あの|えっと|ちょっと|じゃあ|検索して|検索|調べて|の分|分|レポート|レポーター|リポート|"
           r"インサイト|insight|reporter|report|スキャン|scan|ai|研究|ジャービス|jarvis|一つ|個|件|もの")
RESIDUE_MAX = 4


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).lower())


def _kind(t: str) -> str | None:
    for rid, (_, pattern, _) in REPORTS.items():
        if re.search(pattern, t):
            return rid
    return None


# 種類の語＋読み取りの語の言い方（spec §3.7 B、T-3601）。「新しい」「教えて」「見せて」は話題の質問（「タービンの話を
# 教えて」「タービンの新しい研究は？」）に多いので入れない
_KIND_READ = (r"\d+月\d+日|\d+日|最新|レポート|リポート|スキャン|scan|一覧|題目|題名|タイトル|見出し|列記|並べ|"
              r"件目|番目|つ目|個目|\d+位|中身|内容|まとめ|どうなって|どうなった|読み込|読んで|何件|件数|見つけ|出て")
# 会話の言いかけ・前置き・つなぎ（残りの字数に数えない）。長い語を先に消す
_TALK = (r"あ、|そうだね|そうだ|じゃあ|そしたら|あとさ|なんだけど|だけど|けども|けど|じゃん|だっけ|っけ|やつ|そのうち|"
         r"うち|それ|そこ|これ|あれ|あって|入って|入る|いる|られ|ない|みて|してい|して|やって|ですね|です|だよ|だね|"
         r"何|なに|どう|なって|なった|から|まで|だったら|ちょっと|まず|あと|ok|オーケー|音楽教室|教室|小野|"
         r"一番|いちばん|いつ|だっけ|かな|"      # 2026-11-29 追加（上位 spec §3.8 B）
         r"読み込んで|読み込|読んで|見つけ|出てる|出て|列記|件目|番目|つ目|個目|位|の記事|記事|回|版|対象|期間|"
         r"[…‥]|\.{2,}")
RESIDUE_LOOSE = 2
_DATE = r"\d+年|\d+月\d+日|(?<![月\d])\d{1,2}日|\d+"
_RANK_NO = r"(\d+|[一二三四五六七八九十]+)\s*(?:件目|番目|つ目|個目|位)"
_KANJI_NO = {c: i for i, c in enumerate("一二三四五六七八九", 1)}


def _residue(t: str, loose: bool = False) -> int:
    rest = re.sub(_DATE, "", t)
    patterns = [_IR, *(p for _, p, _ in REPORTS.values())]
    if loose:
        patterns += [_TALK, _KIND_READ]
    for pattern in (*patterns, _FILLER):
        rest = re.sub(pattern, "", rest)
    rest = re.sub(r"[、。,.!！?？・「」『』()（）〜~ー\-]", "", rest)
    return len(rest)


def _saving(t: str) -> bool:
    return bool(re.search(r"保存|記録して|残して|ナレッジ化|追加|メモして|obsidian|送って|メール", t))


def matches(text: str) -> bool:
    """Insight Reporter のレポートの一覧・題目・まとめを求める発言か（spec §3.6・§3.7 B）。話題が残れば False。"""
    t = _norm(text)
    if _saving(t):
        return False
    named = re.search(_IR, t) or (_kind(t) and re.search(r"レポート|リポート|スキャン|scan", t))
    if named and re.search(_ASK, t) and _residue(t) <= RESIDUE_MAX:
        return True
    # 種類の語と読み取りの語（「ピアノ教室どうなってる?」「フィジカルAIの 1 件目何?」）。会話のつなぎは数えない
    return bool(_kind(t) and re.search(_KIND_READ, t) and _residue(t, loose=True) <= RESIDUE_LOOSE)


def rank_of(text: str) -> int | None:
    """「1件目」「3位」「二つ目」の番号。なければ None。"""
    m = re.search(_RANK_NO, _norm(text))
    if not m:
        return None
    value = m.group(1)
    if value.isdigit():
        return int(value)
    if value == "十":
        return 10
    return _KANJI_NO.get(value)


def is_followup(text: str) -> bool:
    """直前に見せた回への続きの質問か（「1件目は?」「その3位の記事」）。番号があり、ほかの話題が残らない。"""
    t = _norm(text)
    return rank_of(t) is not None and not _saving(t) and _residue(t, loose=True) <= RESIDUE_LOOSE


def _day_label(d: date) -> str:
    return f"{d.month}月{d.day}日（{WEEKDAYS[d.weekday()]}）"


def _dates(t: str, today: date) -> list[date]:
    """発言の日付（「11月28日」「28日」）。月がなければ今月（今日より後なら前の月）。年は今日に近い方。"""
    out = []
    for m in re.finditer(r"(\d+)月(\d+)日|(?<![月\d])(\d{1,2})日", t):
        if m.group(1):
            month, day = int(m.group(1)), int(m.group(2))
        else:
            month, day = today.month, int(m.group(3))
            if day > today.day:
                month = month - 1 or 12
        year = today.year if (month, day) <= (today.month, today.day) else today.year - 1
        try:
            out.append(date(year, month, day))
        except ValueError:
            continue
    return out


def _span(report: dict) -> tuple[date, date] | None:
    """対象の期間（_period と同じ場所）。読めなければ None。"""
    p = report.get("period") or {}
    if isinstance(p.get("search_console"), dict):
        p = p["search_console"].get("current") or {}
    try:
        return date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
    except (KeyError, TypeError, ValueError):
        return None


def _by_dates(candidates: list[dict], days: list[date]) -> list[dict]:
    """日付に合う回。作った日が一致するもの → 対象の期間が一致・含むもの、の順に探す。"""
    if len(days) >= 2:
        first, last = days[0], days[-1]
        same = [r for r in candidates if _span(r["report"]) == (first, last)]
        if same:
            return same
    exact = [r for r in candidates if r["day"] in days]
    if exact:
        return exact
    return [r for r in candidates if (span := _span(r["report"]))
            and any(span[0] <= d <= span[1] for d in days)]


_PREVIOUS = r"先週|前回|前の回|ひとつ前|一つ前|1つ前|その前|前の週|前のレポート"


def _pick(text: str, today: date, focus: dict | None = None) -> tuple[str | None, dict | None, str]:
    """(種類, 選んだ回, 選べなかった理由)。種類も日付もなければ (None, None, "")。
    focus は直前の対象 {"kind": 種類, "day": "YYYY-MM-DD"}（発言に種類がないときに使う）。"""
    t = _norm(text)
    rid = _kind(t)
    days = _dates(t, today)
    if rid is None and focus and focus.get("kind") in REPORTS:
        rid = focus["kind"]
        if not days and focus.get("day") and rank_of(t) is not None:
            days = [date.fromisoformat(focus["day"])]
    if rid is None and not days:
        return None, None, ""
    candidates = runs(rid)
    if not candidates:
        return rid, None, "そのレポートはまだありません。"
    if days:
        wanted = _by_dates(candidates, days)
        if not wanted:
            shown = "、".join(f"{d.month}月{d.day}日" for d in days)
            have = "、".join(sorted({_day_label(r['day']) for r in candidates}, reverse=True)[:5])
            return rid, None, f"{shown}のレポートはありません。ある日: {have}"
        if rid is None and len({r["report_id"] for r in wanted}) > 1:
            return None, {"day": wanted[0]["day"], "many": wanted}, ""
        if re.search(_PREVIOUS, t):                  # 「11月28日の前の回」: その日の回のひとつ前（上位 spec §3.9 B）
            older = [r for r in candidates if r["report_id"] == wanted[0]["report_id"] and r["day"] < wanted[0]["day"]]
            if older:
                return older[0]["report_id"], older[0], ""
        return wanted[0]["report_id"], wanted[0], ""
    if re.search(_PREVIOUS, t) and len(candidates) > 1:
        before = candidates[1]
        if focus and focus.get("kind") == rid and focus.get("day"):      # 直前に見せた回の、ひとつ前
            shown = date.fromisoformat(focus["day"])
            older = [r for r in candidates if r["day"] < shown]
            before = older[0] if older else before
        return rid, before, ""
    return rid, candidates[0], ""


def _list_all() -> str:
    lines = ["Insight Reporter のレポート（毎週金曜 18:00 に作成。日付は作った日）:"]
    by_kind = {}
    for run in runs():
        by_kind.setdefault(run["report_id"], []).append(run)
    if not by_kind:
        return "Insight Reporter のレポートが見つかりません（1004 の reports フォルダを読めません）。"
    for rid, items in by_kind.items():
        latest = items[0]
        count = len(latest["report"].get("items") or [])
        what = f"記事 {count} 件" if count else "数値のレポート"
        older = "、".join(_day_label(r["day"]) for r in items[1:])
        lines.append(f"- {_name(rid, latest['report'])}: 最新 {_day_label(latest['day'])}（{what}）"
                     + (f"。前の回: {older}" if older else ""))
    lines.append("「11月20日のフィジカルAIスキャンの題目を全部」のように聞けば、その回の概要と題目を並べます。")
    return "\n".join(lines)


def _show_run(run: dict) -> str:
    r, rid = run["report"], run["report_id"]
    head = f"{_name(rid, r)}、{_day_label(run['day'])}の回（対象 {_period(r)}）"
    if _is_research(r):
        lines = [f"{head}の記事は {len(r['items'])} 件です。"]
        if r.get("overview"):
            lines.append("概要: " + r["overview"][0])
        for i, item in enumerate(r["items"], 1):
            lines.append(f"{item.get('rank', i)}. {item.get('title', '')}（{item.get('source', '')}、"
                         f"{item.get('published_date', '')}）— {item.get('reading_value', '')}")
        for section in r.get("closing_sections") or []:
            if isinstance(section, dict) and section.get("lines"):
                lines.append(f"{section.get('heading', '')}: {section['lines'][0]}")
        lines.append("記事の中身は、続けて「1 位の記事の要点は？」のように聞いてください（検索して答えます）。")
        return "\n".join(lines)
    lines = [f"{head}です。"]
    lines += [f"- {x}" for x in (r.get("summary") or [])[:5]]
    if r.get("recommendations"):
        lines.append("改善の提案:")
        for x in r["recommendations"][:5]:
            if isinstance(x, dict):
                lines.append(f"- {x.get('observation', '')} → {x.get('recommended_action', '')}")
            else:
                lines.append(f"- {x}")
    return "\n".join(lines)


def _show_item(run: dict, rank: int) -> str:
    """回の中の 1 件の記事（続きの「1件目は?」、spec §3.7 B）。"""
    r, rid = run["report"], run["report_id"]
    items = r.get("items") or []
    head = f"{_name(rid, r)}、{_day_label(run['day'])}の回"
    item = next((x for x in items if x.get("rank") == rank), None)
    if item is None and 1 <= rank <= len(items):
        item = items[rank - 1]
    if item is None:
        return f"{head}の記事は {len(items)} 件で、{rank} 件目はありません。"
    lines = [f"{head}の {rank} 位の記事: {item.get('title', '')}",
             f"出典: {item.get('source', '')}、公開: {item.get('published_date', '')}"]
    points = item.get("summary_points") or []
    if points:
        lines.append("要点:")
        lines += [f"- {x}" for x in points[:4]]
    for key, label in (("why_it_matters", "なぜ重要か"), ("reading_value", "読む価値")):
        if item.get(key):
            lines.append(f"{label}: {item[key]}")
    if item.get("url"):
        lines.append(f"URL: {item['url']}")
    return "\n".join(lines)


def answer(text: str = "", today: date | None = None, focus: dict | None = None) -> tuple[str, dict | None]:
    """report-digest の答えと、決まった対象 {"kind", "day"}（決まらなければ None）。1004 のファイルを読むだけ。"""
    today = today or date.today()
    try:
        rid, run, reason = _pick(text, today, focus)
        if reason:
            return reason, ({"kind": rid, "day": None} if rid else None)
        if run is None:
            return _list_all(), None
        if "many" in run:
            return "\n\n".join(_show_run(r) for r in run["many"]), None
        chosen = {"kind": run["report_id"], "day": run["day"].isoformat()}
        rank = rank_of(text)
        if rank is not None and _is_research(run["report"]):
            return _show_item(run, rank), chosen
        return _show_run(run), chosen
    except OSError as e:
        return f"Insight Reporter のレポートを読めませんでした（{type(e).__name__}）。", None


def digest(text: str = "", today: date | None = None) -> str:
    """report-digest の答え（画面に出す文）。1004 のファイルを読むだけ。"""
    return answer(text, today)[0]


def tool_answer(text: str) -> str:
    """会話の道具 insight_report の結果: 答えの前に出典と、その種類の回の一覧（作った日）を付ける（上位 spec §3.9 B）。"""
    message, chosen = answer(text)
    head = "出典: Insight Reporter（1004 のレポートのファイル。作った日の新しい順）。状態: " + (
        "見つかった" if chosen and chosen.get("day") else "該当なし（その日・その種類の回がない）" if chosen else "一覧")
    if chosen and chosen.get("kind"):
        days = "、".join(r["day"].isoformat() for r in runs(chosen["kind"]))
        head += f"。この種類の回: {days or 'なし'}。見せた回: {chosen.get('day') or 'なし'}"
    return head + "\n" + message


def briefing_lines() -> list[str]:
    """会話の始めの概要に入れる、レポートの種類・最新の日付・件数と言い方（spec §3.6）。"""
    try:
        latest = {}
        for run in runs():
            latest.setdefault(run["report_id"], run)
    except OSError:
        return ["- Insight Reporter のレポート: 未確認"]
    lines = [f"- {_name(rid, run['report'])}: 最新 {run['day']}（"
             + (f"記事 {len(run['report']['items'])} 件" if _is_research(run["report"]) else "数値のレポート") + "）"
             for rid, run in latest.items()]
    lines.append("- 調査のレポートは記事ごとに検索 DB に入っている。レポートの一覧・回の中身・何件目の記事は、道具 "
                 "insight_report で取りに行く（言い直しを頼まない）。会話の規則でも「ピアノ教室どうなってる?」"
                 "「フィジカルAIの1件目は?」に答える")
    return lines or ["- Insight Reporter のレポート: なし"]


def main(argv: list[str]) -> int:
    if argv[:1] == ["ingest"]:
        from db import init_db
        init_db()
        print(f"Insight Reporter の取り込み: {ingest_all()}")
        return 0
    if argv[:1] == ["show"]:
        print(digest(" ".join(argv[1:]) or "インサイトレポートの一覧"))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
