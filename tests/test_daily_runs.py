"""日次処理の記録と取り戻し（T-3603、ワークスペースの testing §41）。一時の data フォルダ・偽の時計・偽の処理。"""
import plistlib
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import briefing
import daily_runs
import news_rank
import run_daily

PLIST = Path(__file__).resolve().parent.parent / "scripts" / "launchd" / "com.ohide.jarvis.daily-news.plist"


@pytest.fixture
def daily(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DAILY_DIR", str(tmp_path / "daily"))
    return tmp_path / "daily"


@pytest.fixture
def fake_run(monkeypatch):
    calls = []
    monkeypatch.setattr(run_daily, "run", lambda: calls.append("run"))
    return calls


def test_run_is_recorded(daily, fake_run):
    assert run_daily.main() == 0 and fake_run == ["run"]
    rows = daily_runs.load()
    assert len(rows) == 1 and rows[0]["ok"] is True and rows[0]["mode"] == "manual"
    assert rows[0]["date"] == date.today().isoformat() and rows[0]["started"] <= rows[0]["finished"]
    assert not daily_runs.lock_path().exists()          # ロックは外す


def test_failed_run_is_recorded_and_raised(daily, monkeypatch):
    monkeypatch.setattr(run_daily, "run", lambda: (_ for _ in ()).throw(OSError("取れない")))
    with pytest.raises(OSError):
        run_daily.main()
    row = daily_runs.load()[-1]
    assert row["ok"] is False and row["error"] == "OSError: 取れない" and not daily_runs.lock_path().exists()


def test_should_catch_up(daily):
    morning = datetime(2026, 11, 29, 5, 59)
    assert daily_runs.should_catch_up(morning) == (False, "06:00 より前")
    noon = datetime(2026, 11, 29, 12, 0)
    assert daily_runs.should_catch_up(noon)[0] is True                 # 記録なし
    daily_runs.record(datetime(2026, 11, 29, 6, 0), datetime(2026, 11, 29, 6, 5), False, "catch-up", "x")
    assert daily_runs.should_catch_up(noon)[0] is True                 # 失敗だけなら取り戻す
    daily_runs.record(datetime(2026, 11, 28, 6, 0), datetime(2026, 11, 28, 6, 5), True, "catch-up")
    assert daily_runs.should_catch_up(noon)[0] is True                 # 昨日の成功は数えない
    daily_runs.record(datetime(2026, 11, 29, 7, 0), datetime(2026, 11, 29, 7, 5), True, "catch-up")
    assert daily_runs.should_catch_up(noon) == (False, "今日の分は済んでいる")


def test_catch_up_skips_or_runs(daily, fake_run, monkeypatch):
    monkeypatch.setattr(daily_runs, "should_catch_up", lambda now=None: (False, "今日の分は済んでいる"))
    assert run_daily.main(["--catch-up"]) == 0 and fake_run == [] and daily_runs.load() == []
    monkeypatch.setattr(daily_runs, "should_catch_up", lambda now=None: (True, "今日の分がまだ"))
    assert run_daily.main(["--catch-up"]) == 0 and fake_run == ["run"]
    assert daily_runs.load()[-1]["mode"] == "catch-up"


def test_lock_blocks_second_run_and_stale_lock_is_dropped(daily, fake_run):
    now = datetime.now()
    assert daily_runs.acquire_lock(now) is True
    assert daily_runs.acquire_lock(now + timedelta(minutes=30)) is False       # 動いている間は 2 つ目を止める
    assert run_daily.main() == 0 and fake_run == []                            # 実行しない（ロックはそのまま）
    assert daily_runs.lock_path().exists()
    assert daily_runs.acquire_lock(now + timedelta(hours=7)) is True           # 6 時間を超えた古いロックは捨てる
    daily_runs.release_lock()


def test_plist_runs_catch_up_hourly_and_at_load():
    data = plistlib.loads(PLIST.read_bytes())
    assert data["ProgramArguments"][-2:] == ["/Users/ohide/work/0002_Jarvis2/1003_Jarvis_claude/run_daily.py", "--catch-up"]
    assert data["RunAtLoad"] is True
    assert data["StartCalendarInterval"] == {"Minute": 0}                      # 毎時 0 分（06:00 を含む）


def test_briefing_lines_show_last_success_and_missed_days(daily, monkeypatch):
    now = datetime(2026, 11, 29, 17, 0)
    counts = {"2026-11-23": 47, "2026-11-24": 47, "2026-11-29": 138}
    monkeypatch.setattr(news_rank, "day_counts", lambda a, b: counts)
    daily_runs.record(datetime(2026, 11, 29, 9, 31), datetime(2026, 11, 29, 9, 40), True, "catch-up")
    lines = daily_runs.briefing_lines(now)
    assert lines[0].endswith("の最後の成功: 2026-11-29 09:40")
    assert lines[1].startswith("- 直近 7 日で日次処理が動かなかった日: 11/25、11/26、11/27、11/28（Mac の停止など")
    assert any("日次処理" in line for line in briefing._news())


def test_briefing_lines_without_records(daily, monkeypatch):
    monkeypatch.setattr(news_rank, "day_counts", lambda a, b: {
        (date(2026, 11, 29) - timedelta(days=i)).isoformat(): 30 for i in range(7)})
    lines = daily_runs.briefing_lines(datetime(2026, 11, 29, 17, 0))
    assert "記録なし" in lines[0] and lines[1].endswith("動かなかった日: なし")
