"""日次処理の実行の記録と取り戻し（上位 spec §3.7 C、ADR-0047、T-3603）。

- 記録: data/daily/runs.jsonl（Git の外、追記だけ）に、日付・始めと終わりの時刻・結果を 1 回 1 行で書く。
- 取り戻し: run_daily.py --catch-up は、06:00 を過ぎていて今日の分が成功で終わっていないときだけ実行する。
  launchd の com.ohide.jarvis.daily-news が起動時（RunAtLoad）と毎時 0 分に呼ぶ。電源の切れている間に逃した
  06:00 の分は、launchd が起動後に動かさないため（2026-11-25〜28 に起きた）。
- ロック: data/daily/run.lock で 2 つが同時に動かないようにする。6 時間を超えた古いロックは捨てる。
標準ライブラリだけ。
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import config

START_HOUR = 6                 # 日次処理の時刻（launchd の 06:00 と同じ）
STALE_LOCK = timedelta(hours=6)


def daily_dir() -> Path:
    return Path(os.environ.get("JARVIS_DAILY_DIR", config.CKC_DATA_DIR.parent / "daily"))


def runs_path() -> Path:
    return daily_dir() / "runs.jsonl"


def lock_path() -> Path:
    return daily_dir() / "run.lock"


def record(started: datetime, finished: datetime, ok: bool, mode: str, error: str | None = None) -> None:
    """実行を 1 行追記する。"""
    path = runs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"date": started.date().isoformat(), "started": started.isoformat(timespec="seconds"),
           "finished": finished.isoformat(timespec="seconds"), "ok": ok, "mode": mode}
    if error:
        row["error"] = error[:200]
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def load() -> list[dict]:
    """記録（古い順）。壊れた行は飛ばす。"""
    try:
        lines = runs_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("date"), str):
            rows.append(row)
    return rows


def done_on(day: date) -> bool:
    return any(r.get("ok") is True and r["date"] == day.isoformat() for r in load())


def should_catch_up(now: datetime | None = None) -> tuple[bool, str]:
    """(実行するか, 理由)。06:00 より前と、今日の分が成功で終わっているときは実行しない。"""
    now = now or datetime.now()
    if now.hour < START_HOUR:
        return False, f"{START_HOUR:02d}:00 より前"
    if done_on(now.date()):
        return False, "今日の分は済んでいる"
    return True, "今日の分がまだ"


def acquire_lock(now: datetime | None = None) -> bool:
    """ロックを取る。ほかが動いていれば False。6 時間を超えた古いロックは捨てて取り直す。"""
    now = now or datetime.now()
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                taken = datetime.fromisoformat(path.read_text(encoding="utf-8").split()[0])
            except (OSError, ValueError, IndexError):
                taken = datetime.fromtimestamp(path.stat().st_mtime) if path.exists() else now
            if now - taken <= STALE_LOCK:
                return False
            path.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(f"{now.isoformat(timespec='seconds')} {os.getpid()}\n")
        return True
    return False


def release_lock() -> None:
    lock_path().unlink(missing_ok=True)


def briefing_lines(now: datetime | None = None, days: int = 7) -> list[str]:
    """会話の始めの概要に入れる、日次処理の最後の成功と、直近 days 日で動かなかった日（spec §3.7 C）。"""
    now = now or datetime.now()
    rows = load()
    ok = [r for r in rows if r.get("ok") is True]
    last = max((r.get("finished") or r["started"] for r in ok), default=None)
    lines = [f"- 日次処理（毎朝 06:00。Mac が止まっていた日は、起動後と毎時 0 分にその日の分を取り戻す）の最後の成功: "
             + (last.replace("T", " ")[:16] if last else "記録なし（2026-11-29 から記録）")]
    try:
        import news_rank
        start = now.date() - timedelta(days=days - 1)
        counts = news_rank.day_counts(start, now.date())
    except Exception:  # noqa: BLE001  ニュースが読めなくても記録だけで答える
        counts = {}
    done = {r["date"] for r in ok}
    missed = []
    for i in range(days - 1, 0, -1):          # 今日は除く（まだ 06:00 前のことがある）
        d = now.date() - timedelta(days=i)
        if d.isoformat() not in done and not counts.get(d.isoformat()):
            missed.append(f"{d.month}/{d.day}")
    if missed:
        lines.append(f"- 直近 {days} 日で日次処理が動かなかった日: {'、'.join(missed)}（Mac の停止など。その日の記事は、"
                     "次に動いた日の取り込みに入っていることがある。その日のニュースを聞かれたら、そう答える）")
    else:
        lines.append(f"- 直近 {days} 日で日次処理が動かなかった日: なし")
    return lines
