"""Filename date patterns (immich_autotag.assets.date_correction.extract_date_from_filename)."""

from datetime import UTC, datetime

import pytest

from immich_autotag.assets.date_correction.extract_date_from_filename import (
    extract_date_from_filename,
    is_epoch_filename,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("20251215_092429.jpg", datetime(2025, 12, 15, 9, 24, 29)),
        ("2025-12-15_09-24-29.jpg", datetime(2025, 12, 15, 9, 24, 29)),
        ("2012-08-08 05.51.03.jpg", datetime(2012, 8, 8, 5, 51, 3)),
        ("2012-08-11 12.57.14.jpg", datetime(2012, 8, 11, 12, 57, 14)),
    ],
)
def test_naive_patterns(name, expected):
    got = extract_date_from_filename(name)
    assert got == expected
    assert got.tzinfo is None


@pytest.mark.parametrize("name", ["1377156428704.jpg", "dir/1377156428704.jpg"])
def test_epoch_milliseconds_is_utc_aware(name):
    got = extract_date_from_filename(name)
    assert got == datetime(2013, 8, 22, 7, 27, 8, 704000, tzinfo=UTC)


@pytest.mark.parametrize(
    "name",
    [
        "0123456789012.jpg",  # 1973: before 2000
        "9999999999999.jpg",  # 2286: after 2030
        "12345678901234.jpg",  # 14 digits: not an epoch in milliseconds
        "ID_1377156428704.jpg",  # 13 digits inside a longer name: an id, not a date
        "photo.jpg",
    ],
)
def test_no_date(name):
    assert extract_date_from_filename(name) is None


@pytest.mark.parametrize(
    "name, expected",
    [
        ("1741094276292.jpg", True),
        ("dir/1741094276292.jpg", True),
        ("ID_1741094276292.jpg", False),
        ("2012-08-08 05.51.03.jpg", False),
    ],
)
def test_is_epoch_filename(name, expected):
    assert is_epoch_filename(name) is expected
