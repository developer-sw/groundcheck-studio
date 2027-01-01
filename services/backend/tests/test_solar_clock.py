"""Clock tests independent of the project, reference drawings and solar tables."""

import math

import pytest

from services.backend.app.solar_clock import position, samples


def test_published_spa_observer_example_and_geometric_elevation():
    # Reda & Andreas, NREL/TP-560-34302, Appendix A calculation example.
    # 2003-10-17 12:30:30 at UTC-7. The published observer altitude differs
    # from our sea level by 1830.14 m; allow 0.00001 deg for that parallax.
    row = position("2003-10-17", 12 * 60 + 30, 39.742476, -105.1786, "Etc/GMT+7", 0)
    assert row["true_azimuth_deg"] == pytest.approx(194.34024, abs=1e-5)
    assert row["elevation_deg"] == pytest.approx(39.872046, abs=1e-5)
    assert row["azimuth_deg"] == row["true_azimuth_deg"]
    # Including atmospheric refraction would yield apparent elevation 39.88838.
    assert abs(row["elevation_deg"] - 39.88838) > 0.01


def test_civil_midpoints_and_day_limits():
    angles = samples("2024-02-29", 12.5, 30.25, "Africa/Cairo", 31)
    assert [v["minute"] for v in angles] == list(range(480, 1080))
    for row in (angles[0], angles[173], angles[-1]):
        assert row == position(
            "2024-02-29", row["minute"], 12.5, 30.25, "Africa/Cairo", 31
        )
    assert angles[0]["elevation_deg"] > 0 and angles[-1]["elevation_deg"] > 0
    assert (
        position("2024-02-29", 1100, 12.5, 30.25, "Africa/Cairo", 31)["elevation_deg"]
        < 0
    )
    assert position("2024-02-29", 1439, 12.5, 30.25, "UTC", 0)["minute"] == 1439


def test_north_rotation_once_and_camera_independence():
    def point(north):
        return position("2025-05-28", 965, -23.4, 150.2, "Australia/Brisbane", north)

    t = point(0)
    rotated = point(135)
    assert rotated["elevation_deg"] == t["elevation_deg"]
    assert rotated["true_azimuth_deg"] == t["true_azimuth_deg"]
    assert rotated["azimuth_deg"] == pytest.approx((t["true_azimuth_deg"] + 135) % 360)
    assert 0 <= rotated["azimuth_deg"] < 360
    assert rotated == point(-225) == point(495)
    assert point(0) == t


@pytest.mark.parametrize(
    ("zone", "day", "minute", "utc_day", "utc_minute"),
    [
        ("America/New_York", "2024-03-10", 90, "2024-03-10", 390),
        ("America/New_York", "2024-03-10", 210, "2024-03-10", 450),
        ("America/New_York", "2024-11-03", 150, "2024-11-03", 450),
        ("Asia/Kathmandu", "2024-03-01", 15, "2024-02-29", 1110),
        ("Pacific/Kiritimati", "2025-01-01", 30, "2024-12-31", 630),
    ],
)
def test_zone_offsets_preserve_physical_instant(zone, day, minute, utc_day, utc_minute):
    local = position(day, minute, 20, -40, zone, 0)
    utc = position(utc_day, utc_minute, 20, -40, "UTC", 0)
    assert {**local, "minute": utc_minute} == utc


@pytest.mark.parametrize(
    ("day", "minute", "reason"),
    [
        ("2024-03-10", 120, "NONEXISTENT"),
        ("2024-11-03", 90, "AMBIGUOUS"),
    ],
)
def test_dst_missing_or_repeated_wall_minute_is_not_silently_counted(
    day, minute, reason
):
    with pytest.raises(ValueError, match=reason):
        samples(day, 40, -74, "America/New_York", 0, start=0, end=minute + 1)


def test_night_polar_horizon_and_east_positive_longitude():
    summer = samples("2028-06-02", 90, 53, "UTC", 0)
    assert min(q["elevation_deg"] for q in summer) > 0
    winter = samples("2028-06-02", -90, 53, "UTC", 0)
    assert max(q["elevation_deg"] for q in winter) < 0
    # Same UTC instant, east of Greenwich heads toward noon, west toward night.
    east = position("2027-04-01", 360, 0, 90, "UTC", 0)
    west = position("2027-04-01", 360, 0, -90, "UTC", 0)
    assert east["elevation_deg"] > 80 and west["elevation_deg"] < -80


def test_delta_t_is_ephemeris_time_not_a_civil_clock_offset():
    args = ("2032-09-10", 721, 48, 5, "UTC", 0)
    default = position(*args)
    assert position(*args, delta_t=67) == default
    other = position(*args, delta_t=0)
    # 67 s of orbital motion is much less than 67 s of Earth rotation.
    assert 1e-5 < abs(other["elevation_deg"] - default["elevation_deg"]) < 0.005


@pytest.mark.parametrize(
    "invalid",
    [
        {"day": "2023-02-29"},
        {"day": "20260103"},
        {"day": None},
        {"timezone": "Unknown/City"},
        {"timezone": "../UTC"},
        {"latitude": 91},
        {"longitude": -181},
        {"latitude": True},
        {"north_deg": math.nan},
        {"delta_t": math.inf},
        {"start": -1},
        {"start": 1.5},
        {"end": 1441},
        {"start": 400, "end": 400},
    ],
)
def test_bad_observer_or_clock_never_falls_back_to_machine_settings(invalid):
    args = {
        "day": "2028-06-02",
        "latitude": 13,
        "longitude": 27,
        "timezone": "UTC",
        "north_deg": 0,
    }
    with pytest.raises(ValueError, match="SOLAR_"):
        samples(**{**args, **invalid})
