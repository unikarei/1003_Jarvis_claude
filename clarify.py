"""対象があいまいなときに聞き返す（スキル clarify-target、上位 spec §3.7 A、ADR-0046、T-3602）。

「最新のレポートどうなってる?」のように、読み取りを頼んでいるのに対象の種類（Insight Reporter のレポートの種類・
ニュース）が決まらないとき、推測で答えず「〇〇の件ですか？」と聞き返す。次の発言で対象を決め、元の依頼を
その対象のスキル（report-digest・news-digest）で答える。LLM を呼ばない。読み取りだけ。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

import ir_reports

SKILL = "clarify-target"
NEWS = "news"
PENDING_SECONDS = 120          # 聞き返しの答えを待つ長さ
MAX_CANDIDATES = 4
# 呼び名（聞き返しの文）と、元の依頼に足して種類を決める語（ir_reports._kind・news_rank が読む語）
LABELS = {"piano_growth": ("ピアノ教室の集客レポート", "ピアノ教室の"),
          "physical_ai": ("Physical AI Scan", "フィジカルAIスキャンの"),
          "turbine_research": ("タービンの研究スキャン", "タービンのレポートの"),
          NEWS: ("ニュース", "ニュース ")}
_NEWS_WORDS = r"ニュース|記事|ヘッドライン|news"
_GENERIC = r"レポート|リポート|最新|アップデート|更新|新しい|新着"
_READ = r"どうなって|どうなった|見せて|読み込|読んで|教えて|ある|出て|来て|何|なに|どんな|確認|[?？]"
_WORDS = (r"あ、|そうだね|じゃあ|そしたら|あとさ|なんだけど|だけど|けど|じゃん|だっけ|っけ|だったら|やつ|それ|そこ|これ|あれ|"
          r"出てる|出てた|来てる|わかった|分かった|\.+|"
          r"あの|この|その|ちょっと|まず|あと|ok|オーケー|って|ってる|てる|ている|いる|ない|みて|して|かな|"
          r"の|は|を|が|て|で|に|と|な|も|か|よ|ね|中|中身|内容|何か|なにか|今日|最近|今|いま|日|月|\d+|"
          r"どうなって|どうなった|見せて|読み込んで|読み込|読んで|教えて|ある|出て|来て|何|なに|どんな|確認|"
          r"レポート|リポート|最新|アップデート|更新|新しい|新着|版|回|もの|分")
RESIDUE_MAX = 2
_AFFIRM = re.compile(r"^(?:はい|うん|そう|それ|お願い|おねがい|ええ|ok|オーケー|おっけー|イエス|yes)")
_FIRST = re.compile(r"最初|はじめ|初め|前の方|一つ目|1つ目|1番目|1個目")
_LAST = re.compile(r"最後|後の方|あとの方")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "").lower())


def _has_target(t: str) -> bool:
    return ir_reports._kind(t) is not None or re.search(_NEWS_WORDS, t) is not None or re.search(ir_reports._IR, t) is not None


def needs_target(text: str) -> bool:
    """読み取りを頼んでいて、対象の種類が発言にない言い方か（「最新のレポートどうなってる?」）。話題が残れば False。"""
    t = _norm(text)
    if not t or _has_target(t) or ir_reports._saving(t):
        return False
    if not (re.search(_GENERIC, t) and re.search(_READ, t)):
        return False
    rest = re.sub(_WORDS, "", t)
    rest = re.sub(r"[、。,.!！?？・「」『』()（）〜~ー\-…]", "", rest)
    return len(rest) <= RESIDUE_MAX


def candidates(today: date | None = None) -> list[str]:
    """候補の種類（最新の日付の新しい順、最大 4）。レポートの種類ごとの最新と、ニュースのいちばん新しい日。"""
    today = today or date.today()
    latest: dict[str, date] = {}
    try:
        for run in ir_reports.runs():
            latest.setdefault(run["report_id"], run["day"])
    except OSError:
        pass
    try:
        import news_rank
        day = news_rank.latest_day(today)
        if day is not None:
            latest[NEWS] = day
    except Exception:  # noqa: BLE001  ニュースが読めなくても、レポートだけで聞く
        pass
    kinds = [k for k in sorted(latest, key=lambda k: latest[k], reverse=True) if k in LABELS]
    return kinds[:MAX_CANDIDATES]


def question(kinds: list[str]) -> str:
    """聞き返しの文（1 行）。"""
    names = [LABELS[k][0] for k in kinds]
    if not names:
        return "どのレポートのことですか？"
    if len(names) == 1:
        return f"{names[0]}の件ですか？"
    return f"{names[0]}の件ですか？ それとも{'、'.join(names[1:])}のどれかですか？"


def resolve(answer: str, kinds: list[str]) -> str | None:
    """聞き返しへの答え → 種類。決まらなければ None。"""
    t = _norm(answer)
    if not t or not kinds:
        return None
    named = ir_reports._kind(t)
    if named is not None:
        return named
    if re.search(_NEWS_WORDS, t):
        return NEWS
    rank = ir_reports.rank_of(t)
    if rank is not None and 1 <= rank <= len(kinds):
        return kinds[rank - 1]
    if _LAST.search(t):
        return kinds[-1]
    if _FIRST.search(t) or _AFFIRM.match(t):
        return kinds[0]
    return None


def target_skill(kind: str) -> str:
    import news_rank
    return news_rank.SKILL if kind == NEWS else ir_reports.SKILL


def compose(kind: str, text: str) -> str:
    """元の依頼に対象の語を足した文（そのスキルが種類を読めるように）。"""
    return LABELS[kind][1] + (text or "")
