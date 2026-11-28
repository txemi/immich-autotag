"""Date correction: an asset's own filename date wins, and dates go out in local time.

An asset's own filename date wins over its duplicates' dates. Duplicates in Immich are
visually similar assets, not copies of one file: three screenshots of the same screen
taken hours apart form a duplicate group, and each keeps its own time (txemi, Q1678).
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from immich_autotag.assets.asset_response_wrapper import AssetResponseWrapper
from immich_autotag.assets.date_correction import extraction_timezone
from immich_autotag.assets.date_correction.asset_date_candidate import (
    AssetDateCandidate,
)
from immich_autotag.assets.date_correction.asset_date_candidates import (
    AssetDateCandidates,
)
from immich_autotag.assets.date_correction.asset_date_sources_list import (
    AssetDateSourcesList,
)
from immich_autotag.assets.date_correction.core_logic import _helpers
from immich_autotag.assets.date_correction.core_logic.step_result import (
    DateCorrectionStepResult,
)
from immich_autotag.assets.date_correction.date_source_kind import DateSourceKind


def wrapper(asset_id: str) -> MagicMock:
    w = MagicMock(spec=AssetResponseWrapper)
    w.get_id.return_value = asset_id
    return w


def candidate_set(w: MagicMock, *dates: tuple[DateSourceKind, datetime]):
    cs = AssetDateCandidates(w)
    for kind, date in dates:
        cs.add(AssetDateCandidate(w, kind, date))
    return cs


def sources(main: MagicMock, *sets: AssetDateCandidates) -> AssetDateSourcesList:
    return AssetDateSourcesList(main, list(sets))


@pytest.fixture
def quiet(monkeypatch):
    """No config, no logging: the helpers only need a timezone setting."""
    monkeypatch.setattr(_helpers, "log", lambda *a, **k: None)
    monkeypatch.setattr(extraction_timezone, "log", lambda *a, **k: None)
    monkeypatch.setattr(_helpers, "is_log_level_enabled", lambda *a, **k: False)


def set_timezone(monkeypatch, tz_name):
    date_correction = SimpleNamespace(extraction_timezone=tz_name)
    config = SimpleNamespace(
        duplicate_processing=SimpleNamespace(date_correction=date_correction)
    )
    manager = SimpleNamespace(get_config=lambda: config)
    from immich_autotag.config.manager import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_instance", staticmethod(lambda: manager))


def test_own_candidates_by_kinds_ignores_duplicates():
    main, dup = wrapper("main"), wrapper("dup")
    own = datetime(2026, 5, 3, 11, 1, tzinfo=UTC)
    older = datetime(2026, 5, 3, 8, 0, tzinfo=UTC)
    sl = sources(
        main,
        candidate_set(main, (DateSourceKind.FILENAME, own)),
        candidate_set(dup, (DateSourceKind.FILENAME, older)),
    )
    got = sl.own_candidates_by_kinds([DateSourceKind.FILENAME])
    assert [c.get_aware_date() for c in got] == [own]
    assert len(sl.candidates_by_kinds([DateSourceKind.FILENAME])) == 2


def test_own_filename_date_wins_over_older_duplicate(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main, dup = wrapper("main"), wrapper("dup")
    own = datetime(2026, 5, 3, 11, 1, tzinfo=UTC)
    older_dup = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
    immich_date = own + timedelta(days=5)
    sl = sources(
        main,
        candidate_set(main, (DateSourceKind.FILENAME, own)),
        candidate_set(dup, (DateSourceKind.FILENAME, older_dup)),
    )
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
    assert result == DateCorrectionStepResult.FIXED
    main.update_date.assert_called_once_with(new_date=own)


def test_own_date_already_right_exits_without_looking_at_duplicates(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main, dup = wrapper("main"), wrapper("dup")
    own = datetime(2026, 5, 3, 11, 1, tzinfo=UTC)
    sl = sources(
        main,
        candidate_set(main, (DateSourceKind.WHATSAPP_FILENAME, own)),
        candidate_set(dup, (DateSourceKind.FILENAME, own - timedelta(days=30))),
    )
    result = _helpers.check_filename_candidate_and_fix(main, sl, own)
    assert result == DateCorrectionStepResult.EXIT
    main.update_date.assert_not_called()


def test_own_date_newer_than_immich_exits_without_writing(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main, dup = wrapper("main"), wrapper("dup")
    immich_date = datetime(2026, 5, 3, 11, 1, tzinfo=UTC)
    sl = sources(
        main,
        candidate_set(main, (DateSourceKind.FILENAME, immich_date + timedelta(days=3))),
        candidate_set(dup, (DateSourceKind.FILENAME, immich_date - timedelta(days=9))),
    )
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
    assert result == DateCorrectionStepResult.EXIT
    main.update_date.assert_not_called()


@pytest.mark.parametrize("seconds", [1, 6, 59])
def test_own_time_a_few_seconds_older_is_noise(quiet, monkeypatch, seconds):
    """A camera filename has no milliseconds and is a second or a few before the
    recorded instant: the date is already right and must not be moved."""
    set_timezone(monkeypatch, None)
    main = wrapper("main")
    immich_date = datetime(2026, 11, 27, 12, 51, 1, tzinfo=UTC)
    sl = sources(
        main,
        candidate_set(
            main,
            (DateSourceKind.FILENAME, immich_date - timedelta(seconds=seconds)),
        ),
    )
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
    assert result == DateCorrectionStepResult.EXIT
    main.update_date.assert_not_called()


def test_own_time_a_minute_or_more_older_is_fixed(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main = wrapper("main")
    immich_date = datetime(2026, 11, 27, 12, 51, 1, tzinfo=UTC)
    own = immich_date - timedelta(minutes=1)
    sl = sources(main, candidate_set(main, (DateSourceKind.FILENAME, own)))
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
    assert result == DateCorrectionStepResult.FIXED
    main.update_date.assert_called_once_with(new_date=own)


def epoch_name_set(w: MagicMock, date: datetime) -> AssetDateCandidates:
    cs = AssetDateCandidates(w)
    millis = int(date.timestamp() * 1000)
    cs.add(AssetDateCandidate(w, DateSourceKind.FILENAME, date, Path(f"{millis}.jpg")))
    return cs


def test_epoch_name_does_not_move_the_time_of_a_right_day(quiet, monkeypatch):
    """An epoch name is when an app saved the file: a batch saved together gets names
    milliseconds apart, while each photo keeps its own taken time in Immich."""
    set_timezone(monkeypatch, None)
    main = wrapper("main")
    saved = datetime(2025, 3, 4, 13, 17, 56, 292000, tzinfo=UTC)
    for immich_date in (saved + timedelta(minutes=16), saved + timedelta(hours=23)):
        sl = sources(main, epoch_name_set(main, saved))
        result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
        assert result == DateCorrectionStepResult.EXIT
    main.update_date.assert_not_called()


def test_epoch_name_fixes_a_wrong_day(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main = wrapper("main")
    saved = datetime(2013, 8, 22, 7, 27, 8, 704000, tzinfo=UTC)
    imported = datetime(2026, 11, 17, 10, 7, 20, tzinfo=UTC)
    sl = sources(main, epoch_name_set(main, saved))
    result = _helpers.check_filename_candidate_and_fix(main, sl, imported)
    assert result == DateCorrectionStepResult.FIXED
    main.update_date.assert_called_once_with(new_date=saved)


def test_without_own_date_takes_oldest_of_group(quiet, monkeypatch):
    set_timezone(monkeypatch, None)
    main, dup = wrapper("main"), wrapper("dup")
    immich_main = datetime(2026, 5, 10, 9, 0, tzinfo=UTC)
    oldest = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
    sl = sources(
        main,
        candidate_set(main, (DateSourceKind.IMMICH, immich_main)),
        candidate_set(dup, (DateSourceKind.FILENAME, oldest)),
    )
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_main)
    assert result == DateCorrectionStepResult.FIXED
    main.update_date.assert_called_once_with(new_date=oldest)


def test_date_is_sent_in_extraction_timezone(quiet, monkeypatch):
    set_timezone(monkeypatch, "Europe/Madrid")
    main = wrapper("main")
    taken = datetime(2026, 5, 3, 9, 1, tzinfo=UTC)  # 11:01 in Madrid
    sl = sources(main, candidate_set(main, (DateSourceKind.FILENAME, taken)))
    _helpers.check_filename_candidate_and_fix(main, sl, taken + timedelta(days=5))
    sent = main.update_date.call_args.kwargs["new_date"]
    assert (sent.hour, sent.minute) == (11, 1)
    assert sent.utcoffset() == timedelta(hours=2)


@pytest.mark.parametrize("tz_name", [None, "", "Not/AZone", "Europe"])
def test_to_extraction_timezone_falls_back_unchanged(quiet, monkeypatch, tz_name):
    set_timezone(monkeypatch, tz_name)
    dt = datetime(2026, 5, 3, 9, 1, tzinfo=UTC)
    out = _helpers.to_extraction_timezone(dt)
    assert out == dt and out.utcoffset() == timedelta(0)


def test_to_extraction_timezone_keeps_the_instant(monkeypatch):
    set_timezone(monkeypatch, "Europe/Madrid")
    dt = datetime(2026, 1, 3, 9, 1, tzinfo=UTC)
    out = _helpers.to_extraction_timezone(dt)
    assert out == dt
    assert out.tzinfo == ZoneInfo("Europe/Madrid") and out.hour == 10


@pytest.mark.parametrize("missing", ["duplicate_processing", "date_correction"])
def test_to_extraction_timezone_without_config_section(monkeypatch, missing):
    if missing == "duplicate_processing":
        config = SimpleNamespace(duplicate_processing=None)
    else:
        config = SimpleNamespace(
            duplicate_processing=SimpleNamespace(date_correction=None)
        )
    manager = SimpleNamespace(get_config=lambda: config)
    from immich_autotag.config.manager import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_instance", staticmethod(lambda: manager))
    dt = datetime(2026, 5, 3, 9, 1, tzinfo=UTC)
    assert _helpers.to_extraction_timezone(dt) is dt


@pytest.mark.parametrize("tz_name", ["Europe", "Not/AZone"])
def test_naive_filename_date_with_invalid_timezone_does_not_abort(
    quiet, monkeypatch, tz_name
):
    """A filename date is naive; an invalid extraction_timezone reads it as UTC."""
    set_timezone(monkeypatch, tz_name)
    main = wrapper("main")
    naive = datetime(2025, 12, 15, 9, 24, 29)  # from 20251215_092429.jpg
    sl = sources(main, candidate_set(main, (DateSourceKind.FILENAME, naive)))
    immich_date = datetime(2025, 12, 20, 9, 0, tzinfo=UTC)
    result = _helpers.check_filename_candidate_and_fix(main, sl, immich_date)
    assert result == DateCorrectionStepResult.FIXED
    main.update_date.assert_called_once_with(new_date=naive.replace(tzinfo=UTC))


def test_naive_date_is_read_in_extraction_timezone(monkeypatch):
    set_timezone(monkeypatch, "Europe/Madrid")
    naive = datetime(2025, 12, 15, 9, 24, 29)
    got = AssetDateCandidate(wrapper("a"), DateSourceKind.FILENAME, naive)
    assert got.get_aware_date() == naive.replace(tzinfo=ZoneInfo("Europe/Madrid"))


@pytest.mark.parametrize("user_tz", ["Europe", ""])
def test_get_aware_date_with_invalid_user_tz_falls_back(quiet, monkeypatch, user_tz):
    set_timezone(monkeypatch, None)
    naive = datetime(2025, 12, 15, 9, 24, 29)
    got = AssetDateCandidate(wrapper("a"), DateSourceKind.FILENAME, naive)
    assert got.get_aware_date(user_tz=user_tz) == naive.replace(tzinfo=UTC)
