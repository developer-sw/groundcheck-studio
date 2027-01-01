"""Solar centre at a civil minute midpoint, independent of any drawing data.

Reda & Andreas, Solar Position Algorithm, NREL/TP-560-34302 (rev. 2008),
sections 3.1–3.14 and Tables A4.2–A4.3. Series use the short VSOP87
Earth terms and IAU 1980 nutation (Meeus, Astronomical Algorithms,
Tables 32.A and 22.A). No atmospheric refraction or observer elevation.
UTC approximates UT1; delta_t is TT minus UT1, in seconds.
"""

from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from math import atan2, cos, degrees, fsum, hypot, isfinite, radians, sin, tan
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# For each power of Julian millennia: (amplitude in 1e-8 units, phase,
# frequency). Angles are radians. Distances are astronomical units.
# fmt: off
_LONGITUDE = (
    (
        (175347046, 0, 0), (3341656, 4.6692568, 6283.07585),
        (34894, 4.6261, 12566.1517), (3497, 2.7441, 5753.3849),
        (3418, 2.8289, 3.5231), (3136, 3.6277, 77713.7715),
        (2676, 4.4181, 7860.4194), (2343, 6.1352, 3930.2097),
        (1324, 0.7425, 11506.7698), (1273, 2.0371, 529.691),
        (1199, 1.1096, 1577.3435), (990, 5.233, 5884.927),
        (902, 2.045, 26.298), (857, 3.508, 398.149),
        (780, 1.179, 5223.694), (753, 2.533, 5507.553),
        (505, 4.583, 18849.228), (492, 4.205, 775.523),
        (357, 2.920, 0.067), (317, 5.849, 11790.629),
        (284, 1.899, 796.298), (271, 0.315, 10977.079),
        (243, 0.345, 5486.778), (206, 4.806, 2544.314),
        (205, 1.869, 5573.143), (202, 2.458, 6069.777),
        (156, 0.833, 213.299), (132, 3.411, 2942.463),
        (126, 1.083, 20.775), (115, 0.645, 0.98),
        (103, 0.636, 4694.003), (102, 0.976, 15720.839),
        (102, 4.267, 7.114), (99, 6.21, 2146.17), (98, 0.68, 155.42),
        (86, 5.98, 161000.69), (85, 1.3, 6275.96), (85, 3.67, 71430.7),
        (80, 1.81, 17260.15), (79, 3.04, 12036.46), (75, 1.76, 5088.63),
        (74, 3.5, 3154.69), (74, 4.68, 801.82), (70, 0.83, 9437.76),
        (62, 3.98, 8827.39), (61, 1.82, 7084.9), (57, 2.78, 6286.6),
        (56, 4.39, 14143.5), (56, 3.47, 6279.55), (52, 0.19, 12139.55),
        (52, 1.33, 1748.02), (51, 0.28, 5856.48), (49, 0.49, 1194.45),
        (41, 5.37, 8429.24), (41, 2.4, 19651.05), (39, 6.17, 10447.39),
        (37, 6.04, 10213.29), (37, 2.57, 1059.38), (36, 1.71, 2352.87),
        (36, 1.78, 6812.77), (33, 0.59, 17789.85), (30, 0.44, 83996.85),
        (30, 2.74, 1349.87), (25, 3.16, 4690.48),
    ),
    (
        (628331966747, 0, 0), (206059, 2.678235, 6283.07585),
        (4303, 2.6351, 12566.1517), (425, 1.59, 3.523),
        (119, 5.796, 26.298), (109, 2.966, 1577.344),
        (93, 2.59, 18849.23), (72, 1.14, 529.69), (68, 1.87, 398.15),
        (67, 4.41, 5507.55), (59, 2.89, 5223.69), (56, 2.17, 155.42),
        (45, 0.4, 796.3), (36, 0.47, 775.52), (29, 2.65, 7.11),
        (21, 5.34, 0.98), (19, 1.85, 5486.78), (19, 4.97, 213.3),
        (17, 2.99, 6275.96), (16, 0.03, 2544.31), (16, 1.43, 2146.17),
        (15, 1.21, 10977.08), (12, 2.83, 1748.02), (12, 3.26, 5088.63),
        (12, 5.27, 1194.45), (12, 2.08, 4694), (11, 0.77, 553.57),
        (10, 1.3, 6286.6), (10, 4.24, 1349.87), (9, 2.7, 242.73),
        (9, 5.64, 951.72), (8, 5.3, 2352.87), (6, 2.65, 9437.76),
        (6, 4.67, 4690.48),
    ),
    (
        (52919, 0, 0), (8720, 1.0721, 6283.0758), (309, 0.867, 12566.152),
        (27, 0.05, 3.52), (16, 5.19, 26.3), (16, 3.68, 155.42),
        (10, 0.76, 18849.23), (9, 2.06, 77713.77), (7, 0.83, 775.52),
        (5, 4.66, 1577.34), (4, 1.03, 7.11), (4, 3.44, 5573.14),
        (3, 5.14, 796.3), (3, 6.05, 5507.55), (3, 1.19, 242.73),
        (3, 6.12, 529.69), (3, 0.31, 398.15), (3, 2.28, 553.57),
        (2, 4.38, 5223.69), (2, 3.75, 0.98),
    ),
    (
        (289, 5.844, 6283.076), (35, 0, 0), (17, 5.49, 12566.15),
        (3, 5.2, 155.42), (1, 4.72, 3.52), (1, 5.3, 18849.23),
        (1, 5.97, 242.73),
    ),
    ((114, 3.142, 0), (8, 4.13, 6283.08), (1, 3.84, 12566.15)),
    ((1, 3.14, 0),),
)
_LATITUDE = (
    (
        (280, 3.199, 84334.662), (102, 5.422, 5507.553),
        (80, 3.88, 5223.69), (44, 3.7, 2352.87), (32, 4, 1577.34),
    ),
    ((9, 3.9, 5507.55), (6, 1.73, 5223.69)),
)
_RADIUS = (
    (
        (100013989, 0, 0), (1670700, 3.0984635, 6283.07585),
        (13956, 3.05525, 12566.15170), (3084, 5.1985, 77713.7715),
        (1628, 1.1739, 5753.3849), (1576, 2.8469, 7860.4194),
        (925, 5.453, 11506.77), (542, 4.564, 3930.21),
        (472, 3.661, 5884.927), (346, 0.964, 5507.553),
        (329, 5.9, 5223.694), (307, 0.299, 5573.143),
        (243, 4.273, 11790.629), (212, 5.847, 1577.344),
        (186, 5.022, 10977.079), (175, 3.012, 18849.228),
        (110, 5.055, 5486.778), (98, 0.89, 6069.78),
        (86, 5.69, 15720.84), (86, 1.27, 161000.69), (65, 0.27, 17260.15),
        (63, 0.92, 529.69), (57, 2.01, 83996.85), (56, 5.24, 71430.7),
        (49, 3.25, 2544.31), (47, 2.58, 775.52), (45, 5.54, 9437.76),
        (43, 6.01, 6275.96), (39, 5.36, 4694), (38, 2.39, 8827.39),
        (37, 0.83, 19651.05), (37, 4.90, 12139.55), (36, 1.67, 12036.46),
        (35, 1.84, 2942.46), (33, 0.24, 7084.90), (32, 0.18, 5088.63),
        (32, 1.78, 398.15), (28, 1.21, 6286.6), (28, 1.90, 6279.55),
        (26, 4.59, 10447.39),
    ),
    (
        (103019, 1.10749, 6283.07585), (1721, 1.0644, 12566.1517),
        (702, 3.142, 0), (32, 1.02, 18849.23), (31, 2.84, 5507.55),
        (25, 1.32, 5223.69), (18, 1.42, 1577.34), (10, 5.91, 10977.08),
        (9, 1.42, 6275.96), (9, 0.27, 5486.78),
    ),
    (
        (4359, 5.7846, 6283.0758), (124, 5.579, 12566.152), (12, 3.14, 0),
        (9, 3.63, 77713.77), (6, 1.87, 5573.14), (3, 5.47, 18849.23),
    ),
    ((145, 4.273, 6283.076), (7, 3.92, 12566.15)),
    ((4, 2.56, 6283.08),),
)

# Integer multipliers D, M, M', F, Ω; sine and cosine coefficients and
# their secular rates in 0.0001 arcseconds per Julian century.
_NUTATION = (
    ( 0, 0, 0, 0, 1, -171996, -174.2, 92025, 8.9),
    (-2, 0, 0, 2, 2, -13187, -1.6, 5736, -3.1),
    ( 0, 0, 0, 2, 2, -2274, -0.2, 977, -0.5),
    ( 0, 0, 0, 0, 2, 2062, 0.2, -895, 0.5),
    ( 0, 1, 0, 0, 0, 1426, -3.4, 54, -0.1),
    ( 0, 0, 1, 0, 0, 712, 0.1, -7, 0),
    (-2, 1, 0, 2, 2, -517, 1.2, 224, -0.6),
    ( 0, 0, 0, 2, 1, -386, -0.4, 200, 0),
    ( 0, 0, 1, 2, 2, -301, 0, 129, -0.1),
    (-2,-1, 0, 2, 2, 217, -0.5, -95, 0.3),
    (-2, 0, 1, 0, 0, -158, 0, 0, 0),
    (-2, 0, 0, 2, 1, 129, 0.1, -70, 0),
    ( 0, 0,-1, 2, 2, 123, 0, -53, 0),
    ( 2, 0, 0, 0, 0, 63, 0, 0, 0),
    ( 0, 0, 1, 0, 1, 63, 0.1, -33, 0),
    ( 2, 0,-1, 2, 2, -59, 0, 26, 0),
    ( 0, 0,-1, 0, 1, -58,-0.1, 32, 0),
    ( 0, 0, 1, 2, 1, -51, 0, 27, 0),
    (-2, 0, 2, 0, 0, 48, 0, 0, 0),
    ( 0, 0,-2, 2, 1, 46, 0, -24, 0),
    ( 2, 0, 0, 2, 2, -38, 0, 16, 0),
    ( 0, 0, 2, 2, 2, -31, 0, 13, 0),
    ( 0, 0, 2, 0, 0, 29, 0, 0, 0),
    (-2, 0, 1, 2, 2, 29, 0, -12, 0),
    ( 0, 0, 0, 2, 0, 26, 0, 0, 0),
    (-2, 0, 0, 2, 0, -22, 0, 0, 0),
    ( 0, 0,-1, 2, 1, 21, 0, -10, 0),
    ( 0, 2, 0, 0, 0, 17, -0.1, 0, 0),
    ( 2, 0,-1, 0, 1, 16, 0, -8, 0),
    (-2, 2, 0, 2, 2, -16, 0.1, 7, 0),
    ( 0, 1, 0, 0, 1, -15, 0, 9, 0),
    (-2, 0, 1, 0, 1, -13, 0, 7, 0),
    ( 0,-1, 0, 0, 1, -12, 0, 6, 0),
    ( 0, 0, 2,-2, 0, 11, 0, 0, 0),
    ( 2, 0,-1, 2, 1, -10, 0, 5, 0),
    ( 2, 0, 1, 2, 2, -8, 0, 3, 0),
    ( 0, 1, 0, 2, 2, 7, 0, -3, 0),
    (-2, 1, 1, 0, 0, -7, 0, 0, 0),
    ( 0,-1, 0, 2, 2, -7, 0, 3, 0),
    ( 2, 0, 0, 2, 1, -7, 0, 3, 0),
    ( 2, 0, 1, 0, 0, 6, 0, 0, 0),
    (-2, 0, 2, 2, 2, 6, 0, -3, 0),
    (-2, 0, 1, 2, 1, 6, 0, -3, 0),
    ( 2, 0,-2, 0, 1, -6, 0, 3, 0),
    ( 2, 0, 0, 0, 1, -6, 0, 3, 0),
    ( 0,-1, 1, 0, 0, 5, 0, 0, 0),
    (-2,-1, 0, 2, 1, -5, 0, 3, 0),
    (-2, 0, 0, 0, 1, -5, 0, 3, 0),
    ( 0, 0, 2, 2, 1, -5, 0, 3, 0),
    (-2, 0, 2, 0, 1, 4, 0, 0, 0),
    (-2, 1, 0, 2, 1, 4, 0, 0, 0),
    ( 0, 0, 1,-2, 0, 4, 0, 0, 0),
    (-1, 0, 1, 0, 0, -4, 0, 0, 0),
    (-2, 1, 0, 0, 0, -4, 0, 0, 0),
    ( 1, 0, 0, 0, 0, -4, 0, 0, 0),
    ( 0, 0, 1, 2, 0, 3, 0, 0, 0),
    ( 0, 0,-2, 2, 2, -3, 0, 0, 0),
    (-1,-1, 1, 0, 0, -3, 0, 0, 0),
    ( 0, 1, 1, 0, 0, -3, 0, 0, 0),
    ( 0,-1, 1, 2, 2, -3, 0, 0, 0),
    ( 2,-1,-1, 2, 2, -3, 0, 0, 0),
    ( 0, 0, 3, 2, 2, -3, 0, 0, 0),
    ( 2,-1, 0, 2, 2, -3, 0, 0, 0),
)
# fmt: on


def _series(coefficients, t):
    value = 0.0
    for terms in reversed(coefficients):
        value = t * value + fsum(a * cos(b + c * t) for a, b, c in terms)
    return value * 1e-8


def _tilt(t):
    d = radians(297.85036 + 445267.111480 * t - 0.0019142 * t * t + t**3 / 189474)
    m = radians(357.52772 + 35999.050340 * t - 0.0001603 * t * t - t**3 / 300000)
    moon = radians(134.96298 + 477198.867398 * t + 0.0086972 * t * t + t**3 / 56250)
    f = radians(93.27191 + 483202.017538 * t - 0.0036825 * t * t + t**3 / 327270)
    node = radians(125.04452 - 1934.136261 * t + 0.0020708 * t * t + t**3 / 450000)
    longitude = obliquity = 0.0
    for i, j, k, l, n, a, b, c, e in _NUTATION:
        phase = i * d + j * m + k * moon + l * f + n * node
        longitude += (a + b * t) * sin(phase)
        obliquity += (c + e * t) * cos(phase)
    u = t / 100
    mean = fsum(
        coef * u**order
        for order, coef in enumerate(
            (
                84381.448,
                -4680.93,
                -1.55,
                1999.25,
                -51.38,
                -249.67,
                -39.05,
                7.12,
                27.87,
                5.79,
                2.45,
            )
        )
    )
    return longitude / 36_000_000, radians((mean + obliquity / 10_000) / 3600)


@lru_cache(maxsize=2048)
def _ephemeris(utc_seconds, delta_t):
    """Cache only celestial quantities, never a location or a project."""
    jd = 2440587.5 + utc_seconds / 86400
    jc = (jd - 2451545) / 36525
    t = (jd + delta_t / 86400 - 2451545) / 36525
    r = _series(_RADIUS, t / 10)
    nutation, tilt = _tilt(t)
    lon = _series(_LONGITUDE, t / 10) + radians(180 + nutation - 20.4898 / (r * 3600))
    lat = -_series(_LATITUDE, t / 10)
    # Geocentric apparent right ascension, declination and sidereal angle.
    ra = atan2(sin(lon) * cos(tilt) - tan(lat) * sin(tilt), cos(lon))
    sin_dec = sin(lat) * cos(tilt) + cos(lat) * sin(tilt) * sin(lon)
    greenwich = (
        280.46061837
        + 360.98564736629 * (jd - 2451545)
        + 0.000387933 * jc**2
        - jc**3 / 38710000
        + nutation * cos(tilt)
    ) % 360
    return radians(greenwich) - ra, sin_dec, sin(radians(8.794 / (3600 * r)))


def _direction(utc_seconds, latitude, longitude, delta_t):
    gha, sz, parallax = _ephemeris(utc_seconds, delta_t)
    h = gha + radians(longitude)
    phi = radians(latitude)
    # Subtract the ellipsoidal observer vector at altitude 0 before
    # rotating into the local east/north/up frame. No refraction correction.
    ratio = 0.99664719
    u = atan2(ratio * sin(phi), cos(phi))
    cos_dec = max(0, 1 - sz * sz) ** 0.5
    x = cos_dec * cos(h) - parallax * cos(u)
    z = sz - parallax * ratio * sin(u)
    east = -cos_dec * sin(h)
    north = cos(phi) * z - sin(phi) * x
    up = sin(phi) * z + cos(phi) * x
    return degrees(atan2(east, north)) % 360, degrees(atan2(up, hypot(east, north)))


def _midpoint(day, minute, zone):
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    local = start + timedelta(minutes=minute, seconds=30)
    try:
        utc = local.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("SOLAR_DATE_REQUIRED") from exc
    if utc.astimezone(zone) != local:
        raise ValueError("SOLAR_NONEXISTENT_TIME")
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("SOLAR_AMBIGUOUS_TIME")
    return int(utc.timestamp())


def samples(
    day: str,
    latitude: float,
    longitude: float,
    timezone: str,
    north_deg: float,
    delta_t: float = 67.0,
    start: int = 480,
    end: int = 1080,
) -> list[dict]:
    """Local wall-clock minutes [start,end), each evaluated at second 30.

    Longitude is east-positive. Both azimuths increase clockwise; north_deg
    is the clockwise bearing of assumed north from CAD +Y. A geometric
    elevation <= 0 is night and must not be sent to a shadow projector.
    """
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440:
        raise ValueError("SOLAR_MINUTE_REQUIRED")
    if (
        not all(
            type(v) in (int, float) for v in (latitude, longitude, north_deg, delta_t)
        )
        or not (-90 <= latitude <= 90 and -180 <= longitude <= 180)
        or not isfinite(north_deg % 360)
        or not -86400 < delta_t < 86400
    ):
        raise ValueError("SOLAR_COORDINATES_REQUIRED")
    try:
        civil = date.fromisoformat(day)
    except (TypeError, ValueError) as exc:
        raise ValueError("SOLAR_DATE_REQUIRED") from exc
    if civil.isoformat() != day:
        raise ValueError("SOLAR_DATE_REQUIRED")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
        raise ValueError("SOLAR_TIMEZONE_REQUIRED") from exc
    rows = []
    for minute in range(start, end):
        when = _midpoint(civil, minute, zone)
        az, elevation = _direction(when, latitude, longitude, delta_t)
        rows.append(
            {
                "minute": minute,
                "true_azimuth_deg": az,
                "azimuth_deg": (az + (north_deg % 360)) % 360,
                "elevation_deg": elevation,
            }
        )
    return rows


def position(
    day: str,
    minute: int,
    latitude: float,
    longitude: float,
    timezone: str,
    north_deg: float,
    delta_t: float = 67.0,
) -> dict:
    """One civil-minute midpoint, with exactly the same convention as samples."""
    if type(minute) is not int:
        raise ValueError("SOLAR_MINUTE_REQUIRED")
    return samples(
        day, latitude, longitude, timezone, north_deg, delta_t, minute, minute + 1
    )[0]
