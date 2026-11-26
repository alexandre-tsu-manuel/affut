from math import asin, cos, radians, sin, sqrt


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * asin(sqrt(a))


def km_range(d_km: float, precision_m) -> dict:
    """Distance of a possibly blurred point: exact -> min == max; blurred by r -> d -/+ r;
    city-level (precision None) -> only the centre value, min/max unknown."""
    if precision_m is None:
        return {"km": round(d_km, 3), "km_min": None, "km_max": None}
    r = float(precision_m) / 1000.0
    return {"km": round(d_km, 3), "km_min": round(max(0.0, d_km - r), 3), "km_max": round(d_km + r, 3)}


def in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def km_to_line(lat: float, lon: float, line: list) -> float:
    """Distance from a point to a polyline [[lon, lat], ...] (local flat approximation)."""
    from math import cos, hypot, radians
    kx, ky = 111.32 * cos(radians(lat)), 110.57
    best = float("inf")
    px, py = None, None
    for pt in line:
        x, y = (pt[0] - lon) * kx, (pt[1] - lat) * ky
        if px is None:
            best = min(best, hypot(x, y))
        else:
            dx, dy = x - px, y - py
            t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(px * dx + py * dy) / (dx * dx + dy * dy)))
            best = min(best, hypot(px + t * dx, py + t * dy))
        px, py = x, y
    return best


def km_to_polygon(lat: float, lon: float, rings: list) -> float:
    """0 inside the polygon [outer, holes...], else the distance to its outline."""
    if in_ring(lon, lat, rings[0]) and not any(in_ring(lon, lat, h) for h in rings[1:]):
        return 0.0
    return min(km_to_line(lat, lon, r) for r in rings)
