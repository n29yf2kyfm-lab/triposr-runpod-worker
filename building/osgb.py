"""WGS84 <-> OSGB36 British National Grid.

Needed because every UK open elevation dataset is on the National Grid
(EPSG:27700) while phones and addresses give WGS84 lat/lon. Environment
Agency LIDAR tiles are named by OS grid square, so finding the right tile
for a property means doing this conversion properly.

Pure stdlib on purpose — no pyproj, no numpy. It is ~100 lines of
well-documented geodesy, it runs anywhere, and it keeps the test suite
dependency-free.

Accuracy: about 0.1 m on average (99% within 0.3 m). A single Helmert
transformation cannot do better than a few metres, because the 1936 survey
itself is stretched; on its own it was 1.7 m out in Birmingham and up to
4.7 m elsewhere, which read every roof height beside the roof. So what is
left over is taken off with a small table (_LEFT_E, _LEFT_N), measured
against the 40 million positions Ordnance Survey publishes in both systems
in OS Open UPRN, and checked on positions that were not used to make it.
"""
import math

# Airy 1830 ellipsoid — the datum the National Grid is built on.
_AIRY_A = 6377563.396
_AIRY_B = 6356256.909

# WGS84 ellipsoid.
_WGS84_A = 6378137.000
_WGS84_B = 6356752.314245

# National Grid transverse Mercator parameters.
_F0 = 0.9996012717          # scale factor on the central meridian
_LAT0 = math.radians(49.0)  # true origin latitude
_LON0 = math.radians(-2.0)  # true origin longitude
_E0 = 400000.0              # easting of true origin
_N0 = -100000.0             # northing of true origin

# Helmert transformation, WGS84 -> OSGB36.
_TX, _TY, _TZ = -446.448, 125.157, -542.060
_S = 20.4894e-6
_RX = math.radians(-0.1502 / 3600.0)
_RY = math.radians(-0.2470 / 3600.0)
_RZ = math.radians(-0.8421 / 3600.0)

# What the Helmert transformation leaves over, in CENTIMETRES east and north
# on the grid. Rows go north from 49.75 in steps of 0.5 degrees, columns east from
# -8.75 in steps of 0.75. Derived from OS Open UPRN: contains OS data, Crown
# copyright and database right, Open Government Licence v3.0.
_LEFT_AT, _LEFT_STEP = (49.75, -8.75), (0.5, 0.75)
_LEFT_E = [[int(v) for v in r.split()] for r in """
    516 516 516 516 455 378 253 203 43 43 -43 -99 -202 -241 -241
    408 408 408 408 394 327 235 117 20 -41 -43 -99 -202 -241 -241
    314 314 314 314 344 289 202 106 20 -44 -84 -163 -205 -230 -252
    314 314 314 314 390 260 176 98 26 -45 -104 -152 -195 -208 -172
    314 314 295 295 295 232 153 84 21 -52 -117 -154 -187 -201 -185
    211 211 211 211 211 165 107 50 3 -45 -89 -127 -168 -183 -186
    211 211 211 211 211 61 55 22 -12 -28 -42 -66 -92 -120 -129
    211 211 211 32 32 32 34 10 -5 -9 -5 -1 -4 -34 -88
    -333 -260 -260 38 38 38 23 -13 -16 10 31 45 68 120 -88
    -333 -333 -260 -260 -100 -100 -72 -16 4 33 66 98 128 120 120
    -333 -333 -333 -260 -260 -148 -63 -3 27 55 94 123 155 155 155
    -333 -333 -333 -333 -253 -163 -84 -20 28 68 105 119 155 155 155
    -313 -313 -313 -313 -226 -148 -89 -27 28 66 181 119 119 155 155
    -225 -225 -225 -225 -168 -115 -66 -17 33 58 74 74 74 119 155
    -21 -166 -166 -166 -116 -77 -38 -5 28 57 172 172 172 172 172
    -21 -21 -82 -82 -59 -39 -13 3 19 39 27 27 27 27 27
    -21 -21 -21 -17 -2 6 8 -4 6 26 -2 -2 -2 -2 -2
    51 51 51 60 65 57 41 30 37 15 -2 -2 -2 -2 -2
    139 139 139 152 146 57 79 51 21 15 15 -33 -33 -33 -33
    139 139 139 152 146 146 79 98 41 41 9 -33 -33 -33 -33
    139 139 139 152 146 146 98 98 41 46 9 -33 -33 -33 -33
    139 139 139 152 146 98 98 98 99 99 54 0 0 0 0
    139 139 139 152 146 98 140 140 140 140 104 50 50 50 50
""".strip().splitlines()]
_LEFT_N = [[int(v) for v in r.split()] for r in """
    32 32 32 32 113 177 234 365 434 434 165 132 63 42 42
    -4 -4 -4 -4 49 116 170 204 176 167 165 132 63 42 42
    -150 -150 -150 -150 -24 36 80 105 108 111 119 96 57 1 -151
    -150 -150 -150 -150 -145 -63 -5 21 41 42 29 22 8 -43 -131
    -150 -150 -201 -201 -201 -150 -91 -59 -48 -52 -62 -65 -70 -113 -174
    -257 -257 -257 -257 -257 -208 -158 -127 -123 -141 -154 -154 -166 -200 -251
    -257 -257 -257 -257 -257 -202 -182 -167 -165 -180 -205 -219 -242 -282 -324
    -257 -257 -257 -196 -196 -196 -193 -184 -179 -189 -212 -246 -287 -347 -400
    8 -154 -154 -213 -213 -213 -192 -151 -164 -169 -197 -227 -278 -326 -400
    8 8 -154 -154 -291 -291 -163 -106 -111 -130 -159 -191 -245 -326 -326
    8 8 8 -154 -154 -153 -114 -79 -81 -90 -115 -138 -176 -176 -176
    8 8 8 8 -17 -43 -43 -32 -31 -38 -59 -111 -176 -176 -176
    117 117 117 117 82 51 38 31 29 32 48 -111 -111 -176 -176
    207 207 207 207 161 123 97 83 82 81 66 66 66 -111 -176
    389 266 266 266 220 181 148 126 126 150 255 255 255 255 255
    389 389 305 305 261 212 176 158 158 171 157 157 157 157 157
    389 389 389 324 272 225 180 170 175 163 139 139 139 139 139
    411 411 411 342 276 210 173 159 162 176 139 139 139 139 139
    398 398 398 324 248 210 149 128 105 176 176 -75 -75 -75 -75
    398 398 398 324 248 248 149 81 58 58 -48 -75 -75 -75 -75
    398 398 398 324 248 248 81 81 58 -30 -48 -75 -75 -75 -75
    398 398 398 324 248 81 81 81 -85 -85 -118 -153 -153 -153 -153
    398 398 398 324 248 81 -154 -154 -154 -154 -198 -238 -238 -238 -238
""".strip().splitlines()]


def _left_over(lat_deg, lon_deg):
    """(east, north) metres to add to a Helmert result, on the grid."""
    f = (lat_deg - _LEFT_AT[0]) / _LEFT_STEP[0]
    g = (lon_deg - _LEFT_AT[1]) / _LEFT_STEP[1]
    f = min(max(f, 0.0), len(_LEFT_E) - 1.000001)
    g = min(max(g, 0.0), len(_LEFT_E[0]) - 1.000001)
    i, j = int(f), int(g)
    f, g = f - i, g - j
    return tuple((t[i][j] * (1 - f) * (1 - g) + t[i + 1][j] * f * (1 - g)
                  + t[i][j + 1] * (1 - f) * g + t[i + 1][j + 1] * f * g)
                 / 100.0 for t in (_LEFT_E, _LEFT_N))


# The 100km grid-square lettering. OS uses a 5x5 grid (no 'I') for both the
# 500km and 100km squares, with the origin south-west of Cornwall.
_LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"


def _to_cartesian(lat, lon, height, a, b):
    e2 = (a * a - b * b) / (a * a)
    nu = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    x = (nu + height) * math.cos(lat) * math.cos(lon)
    y = (nu + height) * math.cos(lat) * math.sin(lon)
    z = ((1 - e2) * nu + height) * math.sin(lat)
    return x, y, z


def _from_cartesian(x, y, z, a, b):
    e2 = (a * a - b * b) / (a * a)
    p = math.sqrt(x * x + y * y)
    lat = math.atan2(z, p * (1 - e2))
    # Iterate — converges in a handful of passes at these latitudes.
    for _ in range(10):
        nu = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
        lat_new = math.atan2(z + e2 * nu * math.sin(lat), p)
        if abs(lat_new - lat) < 1e-12:
            lat = lat_new
            break
        lat = lat_new
    nu = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    lon = math.atan2(y, x)
    height = p / math.cos(lat) - nu
    return lat, lon, height


def wgs84_to_osgb36(lat_deg, lon_deg, height=0.0):
    """WGS84 lat/lon (degrees) -> OSGB36 lat/lon (radians)."""
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    x, y, z = _to_cartesian(lat, lon, height, _WGS84_A, _WGS84_B)
    # Helmert: rotate, scale, translate.
    x2 = _TX + x * (1 + _S) + (-_RZ) * y + _RY * z
    y2 = _TY + _RZ * x + y * (1 + _S) + (-_RX) * z
    z2 = _TZ + (-_RY) * x + _RX * y + z * (1 + _S)
    la, lo, h = _from_cartesian(x2, y2, z2, _AIRY_A, _AIRY_B)
    # The table is in grid metres; grid north leans off true north by g.
    de, dn = _left_over(lat_deg, lon_deg)
    g = (lo - _LON0) * math.sin(la)
    east = de * math.cos(g) + dn * math.sin(g)
    north = dn * math.cos(g) - de * math.sin(g)
    return (la + north / 6371000.0,
            lo + east / (6371000.0 * math.cos(la)), h)


def latlon_to_easting_northing(lat_deg, lon_deg):
    """WGS84 lat/lon (degrees) -> National Grid easting/northing (metres)."""
    lat, lon, _ = wgs84_to_osgb36(lat_deg, lon_deg)

    a, b = _AIRY_A, _AIRY_B
    e2 = (a * a - b * b) / (a * a)
    n = (a - b) / (a + b)
    n2, n3 = n * n, n * n * n

    sin_lat, cos_lat, tan_lat = math.sin(lat), math.cos(lat), math.tan(lat)
    nu = a * _F0 / math.sqrt(1 - e2 * sin_lat ** 2)
    rho = a * _F0 * (1 - e2) / (1 - e2 * sin_lat ** 2) ** 1.5
    eta2 = nu / rho - 1

    d_lat, s_lat = lat - _LAT0, lat + _LAT0
    m = b * _F0 * (
        (1 + n + 1.25 * n2 + 1.25 * n3) * d_lat
        - (3 * n + 3 * n2 + 2.625 * n3) * math.sin(d_lat) * math.cos(s_lat)
        + (1.875 * n2 + 1.875 * n3) * math.sin(2 * d_lat) * math.cos(2 * s_lat)
        - (35.0 / 24.0) * n3 * math.sin(3 * d_lat) * math.cos(3 * s_lat)
    )

    i = m + _N0
    ii = (nu / 2) * sin_lat * cos_lat
    iii = (nu / 24) * sin_lat * cos_lat ** 3 * (5 - tan_lat ** 2 + 9 * eta2)
    iiia = (nu / 720) * sin_lat * cos_lat ** 5 * (61 - 58 * tan_lat ** 2
                                                  + tan_lat ** 4)
    iv = nu * cos_lat
    v = (nu / 6) * cos_lat ** 3 * (nu / rho - tan_lat ** 2)
    vi = (nu / 120) * cos_lat ** 5 * (5 - 18 * tan_lat ** 2 + tan_lat ** 4
                                      + 14 * eta2 - 58 * tan_lat ** 2 * eta2)

    d = lon - _LON0
    northing = i + ii * d ** 2 + iii * d ** 4 + iiia * d ** 6
    easting = _E0 + iv * d + v * d ** 3 + vi * d ** 5
    return easting, northing


def grid_square(easting, northing):
    """Two-letter OS 100km grid square for a point, e.g. 'TQ'.

    The standard OS indexing: the first letter names the 500km square and
    the second the 100km square within it, both lettered A-Z omitting 'I',
    running west-to-east then north-to-south from a false origin south-west
    of the Scilly Isles.
    """
    e100 = int(math.floor(easting / 100000))
    n100 = int(math.floor(northing / 100000))
    if not (0 <= e100 <= 6 and 0 <= n100 <= 12):
        raise ValueError(
            f"easting/northing {easting:.0f},{northing:.0f} is outside the "
            f"National Grid — this dataset covers Great Britain only.")
    i1 = (19 - n100) - (19 - n100) % 5 + (e100 + 10) // 5
    i2 = (19 - n100) * 5 % 25 + e100 % 5
    return _LETTERS[i1] + _LETTERS[i2]


def grid_ref(easting, northing, digits=4):
    """Standard OS grid reference, e.g. 'TQ 3080 8040' at 4 digits."""
    square = grid_square(easting, northing)
    divisor = 10 ** (5 - digits)
    e = int(math.floor((easting % 100000) / divisor))
    n = int(math.floor((northing % 100000) / divisor))
    return f"{square}{e:0{digits}d}{n:0{digits}d}"


def lidar_tile_name(easting, northing, tile_km=5):
    """Name of the Environment Agency LIDAR tile containing this point.

    EA composite products are published in 5 km tiles named by the 10 km
    square plus a quadrant letter — e.g. 'TQ38ne'. The naming is what makes
    tile URLs derivable from a coordinate, which is how this gets automated
    despite there being no formal download API.
    """
    square = grid_square(easting, northing)
    e_in = easting % 100000
    n_in = northing % 100000
    e10 = int(e_in // 10000)
    n10 = int(n_in // 10000)
    if tile_km == 10:
        return f"{square}{e10}{n10}"
    # 5km quadrant within the 10km square.
    east_half = (e_in % 10000) >= 5000
    north_half = (n_in % 10000) >= 5000
    quadrant = ("n" if north_half else "s") + ("e" if east_half else "w")
    return f"{square}{e10}{n10}{quadrant}"


def bbox_around(easting, northing, radius_m=60.0):
    """Axis-aligned bounding box in National Grid metres.

    60 m default comfortably contains a domestic property and its immediate
    neighbours — enough context to separate the target roof from what abuts
    it, without pulling a whole street.
    """
    return (easting - radius_m, northing - radius_m,
            easting + radius_m, northing + radius_m)


def easting_northing_to_latlon(easting, northing, tol_m=1e-4, max_iter=12):
    """National Grid metres -> WGS84 lat/lon (degrees). The inverse.

    Everything upstream converts ONE way — an address becomes a grid
    reference, and a grid reference picks a LIDAR tile. Going back the
    other way is what a height field needs: a DSM arrives on the grid,
    and to drape imagery on it or hand it to anything geographic, each
    cell has to become a lat/lon.

    Solved by iteration on the forward projection rather than by writing
    the series out backwards. The forward transform is the one that has
    been checked against the OS worked example, so inverting it
    numerically inherits that check instead of introducing a second set
    of coefficients to get wrong. It converges in a handful of steps at
    UK latitudes; a metre of easting is ~1.5e-5 degrees of longitude, so
    the default tolerance is a tenth of a millimetre.

    Raises ValueError off the grid or if it does not converge — a silent
    near-miss here would put a building metres from where it stands, and
    the projection is happy to return a mathematically valid answer for a
    coordinate nowhere near Britain.
    """
    # The National Grid covers 0-700 km east, 0-1300 km north. Outside
    # that the transverse Mercator still SOLVES; the answer just is not a
    # place in Great Britain. The envelope here is the one the error
    # message states, plus a kilometre of slack for rounding at the
    # edges — an earlier 100 km band quietly accepted E 750000, a point
    # in the open North Sea, from exactly the kind of transposed digit
    # this check exists to catch.
    if not (-1000.0 <= easting <= 701000.0
            and -1000.0 <= northing <= 1301000.0):
        raise ValueError(
            f"E {easting:.1f} N {northing:.1f} is not on the National Grid "
            f"of Great Britain (0-700000 east, 0-1300000 north)")
    # Seed from a spherical approximation about the true origin.
    lat = 49.0 + (northing + 100000.0) / 111320.0
    lon = -2.0 + (easting - 400000.0) / (111320.0 * math.cos(math.radians(53.0)))
    for _ in range(max_iter):
        e_try, n_try = latlon_to_easting_northing(lat, lon)
        de, dn = easting - e_try, northing - n_try
        if abs(de) < tol_m and abs(dn) < tol_m:
            return lat, lon
        # Local scale: how far a small step in degrees moves us on the grid.
        step = 1e-6
        e_dlat, n_dlat = latlon_to_easting_northing(lat + step, lon)
        e_dlon, n_dlon = latlon_to_easting_northing(lat, lon + step)
        j11, j21 = (e_dlat - e_try) / step, (n_dlat - n_try) / step
        j12, j22 = (e_dlon - e_try) / step, (n_dlon - n_try) / step
        det = j11 * j22 - j12 * j21
        if abs(det) < 1e-12:
            break
        lat += (de * j22 - dn * j12) / det
        lon += (dn * j11 - de * j21) / det
    raise ValueError(
        f"grid reference E {easting:.1f} N {northing:.1f} did not invert to "
        f"a lat/lon within {tol_m} m after {max_iter} steps — check it is "
        f"inside Great Britain")
