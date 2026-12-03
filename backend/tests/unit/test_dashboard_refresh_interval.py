"""看板刷新计划按未来触发时间之间的实际间隔校验。"""

from datetime import datetime

import pytest

from avelis import config, configfile
from avelis.dashboards import refresh
from avelis.governance.errors import Invalid


@pytest.fixture
def clock(monkeypatch):
    settings = config.Settings(database_url="", redis_url="", secret="", business_timezone="UTC")
    monkeypatch.setattr(refresh, "get_settings", lambda: settings)
    monkeypatch.setattr(refresh.analysis, "get_settings", lambda: settings)
    monkeypatch.setattr(refresh, "utcnow", lambda: datetime(2026, 1, 1, 7, 59))


def test_short_refresh_interval_is_rejected(clock):
    with pytest.raises(Invalid, match="刷新间隔不能短于 10 分钟"):
        refresh.refresh_schedule("*/5 * * * *")


@pytest.mark.parametrize("cron", ["*/10 * * * *", "0 8 * * *"])
def test_allowed_refresh_returns_first_trigger(clock, cron):
    assert refresh.refresh_schedule(cron) == (cron, datetime(2026, 1, 1, 8))


def test_later_short_gap_is_rejected(clock):
    # 08:00 到 08:30 符合要求，但 08:30 到 08:35 只有五分钟。
    with pytest.raises(Invalid, match="刷新间隔不能短于 10 分钟"):
        refresh.refresh_schedule("0,30,35 * * * *")


def test_refresh_interval_configuration(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text("[dashboard]\nmin_refresh_minutes = 20\n", encoding="utf-8")
    values = configfile.read_config({"AVELIS_CONFIG": str(path)})
    assert not values.problems
    assert values["AVELIS_DASHBOARD_MIN_REFRESH_MINUTES"] == "20"
    settings = config.build_settings({"AVELIS_SECRET": "dashboard-unit-test", **values})
    assert settings.dashboard_min_refresh_minutes == 20
