"""日次バッチのエントリポイント: 取得 → 要約 → レポート生成を一気通貫で実行する。

レポートはカテゴリ（RSS_FEEDSで設定したカテゴリ）ごとに別ファイルとして出力する。
実行ごとに data/daily/runs.jsonl に記録し、--catch-up は今日の分が済んでいなければ実行する
（launchd が起動時と毎時 0 分に呼ぶ。上位 spec §3.7 C、ADR-0047、T-3603）。

  python run_daily.py              今すぐ実行する
  python run_daily.py --catch-up   06:00 を過ぎていて今日の分が成功で終わっていなければ実行する
"""
import sys
from datetime import datetime

import daily_runs

from config import RSS_FEEDS
from db import init_db
from fetch_news import fetch_all
from generate_report import write_report
from summarize import summarize_all


def run():
    init_db()

    new_sources = fetch_all()
    print(f"[1/4] 新規Source: {len(new_sources)}件")

    new_knowledge = summarize_all()
    print(f"[2/4] 新規Knowledge: {len(new_knowledge)}件")

    # ニュースの採点（上位 spec §3.5.1、T-3300）。失敗しても続く処理は行う
    try:
        from news_rank import score_pending
        scored, failed = score_pending()
        print(f"[2/4] ニュースの採点: {scored}件、採点できず: {failed}件")
    except Exception as e:
        print(f"[2/4] ニュースの採点: スキップ（{type(e).__name__}: {e}）")
    # ニュースの一覧のページ（上位 spec §3.5.3、T-3301）。失敗しても続く処理は行う
    try:
        from news_page import build as build_news_page
        print(f"[2/4] ニュースのページ: {build_news_page()}")
    except Exception as e:
        print(f"[2/4] ニュースのページ: スキップ（{type(e).__name__}: {e}）")

    try:
        from piano_analytics import run_piano_update
        print(f"[3/4] ①ピアノ教室: {run_piano_update()}")
    except Exception as e:
        print(f"[3/4] ①ピアノ教室アクセス分析: スキップ（{type(e).__name__}）")

    # Insight Reporter の調査のレポート（過去の分も記事ごと、上位 spec §3.6、T-3401）。失敗しても続ける
    try:
        from ir_reports import ingest_all
        print(f"[3/4] Insight Reporter の調査のレポート: {ingest_all()}")
    except Exception as e:
        print(f"[3/4] Insight Reporter の調査のレポート: スキップ（{type(e).__name__}: {e}）")

    categories = sorted({feed["category"] for feed in RSS_FEEDS} | {"piano"})
    for i, category in enumerate(categories, 1):
        report_path = write_report(category=category)
        print(f"[4/4] ({i}/{len(categories)}) {category} レポート出力: {report_path}")


def main(argv=None) -> int:
    """argv を省くと今すぐ実行する（テスト・手での実行）。"""
    argv = list(argv or [])
    mode = "catch-up" if "--catch-up" in argv else "manual"
    if mode == "catch-up":
        needed, reason = daily_runs.should_catch_up()
        if not needed:
            return 0                       # 毎時に呼ばれるので、何もしないときはログに書かない
        print(f"[取り戻し] {datetime.now():%Y-%m-%d %H:%M} {reason}のため実行します")
    if not daily_runs.acquire_lock():
        print("[日次処理] ほかの日次処理が動いているため実行しません")
        return 0
    started = datetime.now()
    try:
        run()
    except Exception as e:
        daily_runs.record(started, datetime.now(), False, mode, f"{type(e).__name__}: {e}")
        raise
    finally:
        daily_runs.release_lock()
    daily_runs.record(started, datetime.now(), True, mode)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
