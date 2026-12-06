"""Cutoff helpers: pre-Feb 2026 episodes are skipped, never restamped to today."""
from datetime import date, datetime

from cutoff_date import CUTOFF_DATE_ISO, is_before_cutoff, should_skip_episode_date


def test_cutoff_is_feb_2026():
    assert CUTOFF_DATE_ISO == "2026-02-01"


def test_should_skip_pre_cutoff_date_objects_and_strings():
    assert should_skip_episode_date(date(2025, 12, 2)) is True
    assert should_skip_episode_date(datetime(2025, 12, 2, 10, 48, 57)) is True
    assert should_skip_episode_date("2025-12-02") is True
    assert is_before_cutoff("2025-12-02") is True


def test_should_not_skip_on_or_after_cutoff():
    assert should_skip_episode_date(date(2026, 2, 1)) is False
    assert should_skip_episode_date(date(2026, 12, 2)) is False
    assert should_skip_episode_date("2026-12-03") is False
    assert is_before_cutoff("2026-12-03") is False


def test_unknown_dates_are_not_skipped():
    assert should_skip_episode_date(None) is False
    assert should_skip_episode_date("") is False
    assert should_skip_episode_date("unknown") is False
