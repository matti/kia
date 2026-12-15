"""North-up terminal maps from local Shortbread MBTiles. No web tile requests."""

import gzip
import math
import sqlite3
import time
import unicodedata
from pathlib import Path

from dashboard import AMBER, MINT, MUTED, age, ink

LAND, GREEN, WATER, BLOCK = "192738", "174338", "144c73", "324258"
ROADS = {
    "service": 1, "pedestrian": 1, "living_street": 2, "residential": 2,
    "unclassified": 2, "tertiary": 3, "secondary": 4, "primary": 4,
    "trunk": 5, "motorway": 5,
}
LINES = ("", "647b96", "9bb0c6", "d3e2ef", "ffd281", "ffa865")
DOTS = ((1, 2, 4, 64), (8, 16, 32, 128))
PARKS = {"park", "forest", "wood", "grass", "meadow", "scrub", "garden", "recreation_ground"}


def project(lat, lon, zoom):
    scale = 2 ** zoom
    return ((lon + 180) * scale / 360,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * scale / 2)


def safe_name(text):
    # Tile names are external input. Never emit control characters or wide cells.
    text = unicodedata.normalize("NFC", text or "")
    return "".join(c for c in text if c.isprintable() and not unicodedata.combining(c)
                   and unicodedata.east_asian_width(c) not in ("F", "W")).strip()


class Map:
    def __init__(self, width, height, metres):
        self.w, self.h, self.metres = width, height, metres
        self.bg = [[LAND] * width for _ in range(height)]
        self.dots = [[0] * width for _ in range(height)]
        self.rank = [[0] * width for _ in range(height)]
        self.labels = []

    def area(self, rings, color):
        # Even-odd scanlines handle holes in parks, lakes and buildings.
        crossings = [[] for _ in range(self.h)]
        for ring in rings:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
                start = max(0, math.ceil(min(y1, y2) - .5))
                end = min(self.h, math.ceil(max(y1, y2) - .5))
                for y in range(start, end):
                    crossings[y].append(x1 + (y + .5 - y1) * (x2 - x1) / (y2 - y1))
        for y, row in enumerate(crossings):
            row.sort()
            for a, b in zip(row[::2], row[1::2]):
                for x in range(max(0, math.ceil(a - .5)), min(self.w, math.ceil(b - .5))):
                    self.bg[y][x] = color

    def street(self, points, rank, name):
        visible = []
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            if (max(x1, x2) < 0 or min(x1, x2) >= self.w or
                    max(y1, y2) < 0 or min(y1, y2) >= self.h):
                continue
            steps = max(1, math.ceil(max(abs(x2 - x1) * 2, abs(y2 - y1) * 4)))
            for i in range(steps + 1):
                px = math.floor((x1 + (x2 - x1) * i / steps) * 2)
                py = math.floor((y1 + (y2 - y1) * i / steps) * 4)
                x, y = px // 2, py // 4
                if 0 <= x < self.w and 0 <= y < self.h:
                    if name:
                        visible.append((x, y))
                    else:
                        self.dots[y][x] |= DOTS[px % 2][py % 4]
                        self.rank[y][x] = max(rank, self.rank[y][x])
        if len(visible) >= 5:
            x, y = visible[len(visible) // 2]
            self.labels.append((rank + min(len(visible) / 40, 1), name, x, y, "e3ecf7"))

    def tile(self, layers, tx, ty, scale):
        for layer, color in (("land", GREEN), ("water_polygons", WATER), ("ocean", WATER),
                             ("buildings", BLOCK), ("streets", None), ("street_labels", None),
                             ("place_labels", MINT), ("water_polygons_labels", "84d8ff"),
                             ("pois", AMBER)):
            if layer not in layers or (layer == "buildings" and self.metres > 14):
                continue
            unit = scale / layers[layer]["extent"]

            def transform(p):
                return (tx + p[0] * unit, ty + p[1] * unit / 2)

            for item in layers[layer]["features"]:
                tags, geom = item["properties"], item["geometry"]
                kind = tags.get("kind")
                if layer == "pois" and tags.get("shop") not in (
                        "furniture", "mall", "department_store", "supermarket"):
                    continue
                if layer == "land" and kind not in PARKS:
                    continue
                rank = ROADS.get(kind)
                if layer in ("streets", "street_labels"):
                    if not rank or tags.get("tunnel") or (rank == 1 and self.metres > 12):
                        continue
                coords = geom["coordinates"]
                parts = coords if geom["type"].startswith("Multi") else [coords]
                name = safe_name(tags.get("name"))
                for part in parts:
                    if geom["type"].endswith("Polygon"):
                        self.area([[transform(p) for p in ring] for ring in part], color)
                    elif geom["type"].endswith("LineString") and rank:
                        if layer == "streets" or name:
                            self.street([transform(p) for p in part], rank, name)
                    elif geom["type"].endswith("Point") and name:
                        x, y = transform(part)
                        if 0 <= x < self.w and 0 <= y < self.h:
                            priority = 6
                            if layer == "pois":
                                distance = math.hypot(x - self.w / 2, 2 * y - self.h)
                                priority = 6 + 1 / (1 + distance)
                            self.labels.append((priority, name, int(x), int(y), color))

    def render(self, color):
        def paint(text, fg, bg, bold=False):
            return ink(text, fg, bg=bg, bold=bold) if color else text

        rows = []
        for y in range(self.h):
            row = []
            for x in range(self.w):
                mask = self.dots[y][x]
                bg = self.bg[y][x]
                char = chr(0x2800 + mask) if mask else " "
                if not color and not mask:
                    char = {WATER: "~", GREEN: "·", BLOCK: "▪"}.get(bg, " ")
                row.append(paint(char, LINES[self.rank[y][x]], bg))
            rows.append(row)
        occupied = set()
        seen = set()

        def place(label, x, y, fg, bg):
            start = x - len(label) // 2
            end = start + len(label)
            if start < 0 or end > self.w or any((col, y) in occupied for col in range(start, end)):
                return False
            for line in range(y - 1, y + 2):
                occupied.update((col, line) for col in range(start - 2, end + 2))
            rows[y][start:end] = [paint(c, fg, bg, True) for c in label]
            return True

        place(" ◆ ", self.w // 2, self.h // 2, "0e1a2a", MINT)
        place("↑ N", self.w - 3, 0, "ffffff", LAND)
        limit = self.h * self.w // 150 + 2
        shops_left = max(1, limit // 3)
        for _, name, x, y, fg in sorted(self.labels, reverse=True):
            if fg == AMBER and not shops_left:
                continue
            if name in seen or len(name) > self.w // 2:
                continue
            x = max(len(name) // 2 + 1, min(x, self.w - (len(name) + 1) // 2 - 1))
            if place(name, x, y, fg, LAND) or (
                    fg == AMBER and any(place(name, x, line, fg, LAND)
                                        for line in (y - 2, y + 2) if 0 <= line < self.h)):
                seen.add(name)
                if fg == AMBER:
                    shops_left -= 1
            if len(seen) >= limit:
                break
        return ["".join(row) for row in rows]


def draw(tiles, lat, lon, canvas, zoom):
    import mapbox_vector_tile

    x, y = project(lat, lon, zoom)
    scale = 40075016.686 * math.cos(math.radians(lat)) / 2**zoom / canvas.metres
    left, top = x - canvas.w / (2 * scale), y - canvas.h / scale
    count = 0
    for col in range(math.floor(left), math.ceil(left + canvas.w / scale)):
        for row in range(math.floor(top), math.ceil(top + 2 * canvas.h / scale)):
            result = tiles.execute(
                "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                (zoom, col, 2**zoom - 1 - row)).fetchone()
            if result:
                raw = result[0]
                if raw.startswith(b"\x1f\x8b"):
                    raw = gzip.decompress(raw)
                layers = mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True})
                canvas.tile(layers, (col - left) * scale, (row - top) * scale / 2, scale)
                count += 1
    return count


def load_map(root, lat, lon, canvas, zoom):
    for path in sorted(root.glob("*.mbtiles")):
        db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            meta = dict(db.execute("SELECT name, value FROM metadata"))
            w, s, e, n = map(float, meta["bounds"].split(","))
            if w <= lon <= e and s <= lat <= n:
                return draw(db, lat, lon, canvas, min(zoom, int(meta["maxzoom"])))
        finally:
            db.close()
    return False


def location(data, columns, lines, zoom, color, root=Path("/maps")):
    lat, lon = data["latitude"], data["longitude"]
    if lat is None or lon is None or not (-85 <= lat <= 85 and -180 <= lon <= 180):
        return "Kia has no usable coordinates for this location."
    width = min(105, columns - 3) | 1
    height = min(27, max(9, lines - 9)) | 1
    metres = 10 * 2 ** (16 - zoom)
    canvas = Map(width, height, metres)
    stamp = age(data["position_updated"], time.time())
    source = data.get("source", "Last position")
    title = f"◆ e-Soul   {source}"
    heading = ink(title, AMBER if data.get("warning") else MINT, bold=True) if color else title
    gap = width - len(title) - len(stamp)
    rows = [heading + " " * gap + stamp] if gap >= 2 else [heading, stamp]
    try:
        loaded = load_map(root, lat, lon, canvas, zoom)
    except (OSError, sqlite3.Error, KeyError, ValueError):
        loaded = False
    if loaded:
        rows.extend(canvas.render(color))
        distance = metres * 10
        scale = f"├─────────┤ {distance:g} m"
        point = f"{lat:.6f}, {lon:.6f}"
        rows.extend([point, scale] if width < len(point) + len(scale) + 2
                    else [point + scale.rjust(width - len(point))])
        credit = "© OpenStreetMap contributors"
        if width >= 60:
            credit += "  ·  openstreetmap.org/copyright"
        rows.append(ink(credit, MUTED) if color else credit)
    else:
        rows.extend([f"{lat:.6f}, {lon:.6f}", "No local map coverage."])
    return "\n".join(" " + row for row in rows)


class MobileMap:
    """Collect vector paths for an 800 m square around the car."""
    w, h, metres = 800, 400, 1

    def __init__(self):
        self.features = []
        self.labels = {}

    def tile(self, layers, tx, ty, scale):
        for name in ("land", "water_polygons", "ocean", "streets", "street_labels", "place_labels", "pois"):
            layer = layers.get(name)
            if not layer:
                continue
            unit = scale / layer["extent"]
            for feature in layer["features"]:
                tags, geom = feature["properties"], feature["geometry"]
                kind = tags.get("kind")
                rank = ROADS.get(kind, 0)
                if name == "land" and kind not in PARKS:
                    continue
                if name == "pois" and tags.get("shop") not in ("furniture", "mall", "department_store", "supermarket"):
                    continue
                if name == "streets" and (not rank or tags.get("tunnel")):
                    continue
                coords = geom["coordinates"]
                parts = coords if geom["type"].startswith("Multi") else [coords]
                for part in parts:
                    polygon = geom["type"].endswith("Polygon")
                    points = part[0] if polygon else [part] if geom["type"].endswith("Point") else part
                    path = [(round(tx + p[0] * unit), round(ty * 2 + p[1] * unit)) for p in points]
                    if not path or any(max(a) < 0 or min(a) > 800 for a in zip(*path)):
                        continue
                    label = safe_name(tags.get("name"))
                    if name in ("street_labels", "place_labels", "pois"):
                        visible = [(x, y) for x, y in path if 0 < x < 800 and 0 < y < 800]
                        if label and visible:
                            pos = visible[len(visible) // 2]
                            self.labels[label] = [rank if name == "street_labels" else 6, *pos, label]
                    elif len(self.features) < 2000:
                        self.features.append([rank if name == "streets" else -2 if name == "land" else -1, path])


def mobile_map(data, root=Path("/maps")):
    canvas = MobileMap()
    try:
        if load_map(root, data["latitude"], data["longitude"], canvas, 16):
            result = {"paths": sorted(canvas.features, key=lambda p: p[0]),
                      "labels": sorted(canvas.labels.values(), reverse=True)}
            if sum(len(p) for _, p in result["paths"]) < 90000:
                return result
    except (OSError, sqlite3.Error, KeyError, TypeError, IndexError, ValueError):
        pass
    return None
