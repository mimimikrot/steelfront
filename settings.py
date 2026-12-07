"""Общие константы игры IT STEP ACADEMY FRONT."""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
SAVES = os.path.join(ROOT, "saves")
ASSETS = os.path.join(ROOT, "assets")
COUNTRIES_GEOJSON = os.path.join(DATA, "ne_50m_admin_0_countries.geojson")
CITIES_GEOJSON = os.path.join(DATA, "ne_50m_populated_places.geojson")
MAP_CACHE = os.path.join(DATA, "map_cache.npz")
MAP_META = os.path.join(DATA, "map_meta.json")
MAP_VERSION = 5
CITY_TILE_POP = 400_000
CITY_TILE_R = 3

MAP_W = 4000
LAT_TOP, LAT_BOT = 84.0, -57.0
MAP_SEED = 1939
PROV_AREA_KM2 = 520.0
PROV_EXP = 0.6
PROV_MAX = 520
PROV_MIN_PX = 6
SEA_ZONES = 650
MIN_ISLAND_PX = 8
MIN_SEA_COMPONENT_PX = 250

CONFIG = os.path.join(ROOT, "config.json")
GFX_DEFAULT = {"res": [1600, 900], "fullscreen": False, "relief": True, "smooth": True, "labels": True,
               "cities": True, "effects": True, "fps": 60, "music": 30, "sound": True}
MIN_RES = (1600, 900)


def _load_gfx():
    import json
    g = dict(GFX_DEFAULT)
    try:
        with open(CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k in g and type(v) is type(g[k]):
                g[k] = v
    except (OSError, ValueError, AttributeError):
        pass
    try:
        w, h = int(g["res"][0]), int(g["res"][1])
        g["res"] = [max(MIN_RES[0], min(7680, w)), max(MIN_RES[1], min(4320, h))]
    except (TypeError, ValueError, IndexError):
        g["res"] = list(GFX_DEFAULT["res"])
    g["fps"] = g["fps"] if g["fps"] in (30, 60, 120, 144) else 60
    g["music"] = max(0, min(100, int(g["music"])))
    return g


GFX = _load_gfx()


def save_gfx():
    import json
    try:
        with open(CONFIG + ".tmp", "w", encoding="utf-8") as f:
            json.dump(GFX, f, ensure_ascii=False, indent=1)
        os.replace(CONFIG + ".tmp", CONFIG)
    except OSError:
        pass


SCREEN_W, SCREEN_H = GFX["res"]
TITLE = "IT STEP ACADEMY FRONT"

SPEEDS = [0, 3, 8, 20, 48, 120]

C_BG = (16, 22, 38)
C_PANEL = (22, 30, 52)
C_PANEL2 = (44, 60, 96)
C_BORDER = (86, 118, 186)
C_GOLD = (255, 204, 64)
C_TEXT = (246, 248, 255)
C_DIM = (162, 176, 204)
C_GOOD = (92, 222, 112)
C_BAD = (255, 92, 80)
C_BLUE = (52, 132, 240)
C_GREEN = (64, 186, 84)
C_RED = (226, 70, 64)
C_SEA = (30, 58, 92)
C_SEA_EDGE = (44, 76, 114)
C_LAKE = (40, 70, 104)
