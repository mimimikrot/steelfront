"""Загрузка готовой карты провинций и поиск пути."""
import heapq
import json
import math
import os

import numpy as np

from settings import DATA, MAP_CACHE, MAP_META

TERRAIN = [("Равнина", 1.0, 1.0, 1.0), ("Холмы", 1.25, 0.85, 1.3), ("Горы", 1.5, 0.7, 1.7)]
HILLS, MOUNTAINS = 8.0, 20.0


class WorldMap:
    def __init__(self):
        z = np.load(MAP_CACHE)
        with open(MAP_META, encoding="utf8") as f:
            meta = json.load(f)
        self.pid = z["pid"]
        self.w, self.h = meta["w"], meta["h"]
        self.n_land, self.n_prov = meta["n_land"], meta["n_prov"]
        self.prov_country = z["prov_country"]
        self.cx, self.cy = z["cx"], z["cy"]
        self.lon, self.lat = z["lon"], z["lat"]
        self.area, self.px, self.bbox = z["area"], z["px"], z["bbox"]
        self.countries = meta["countries"]
        self.cities = {int(k): v for k, v in meta["cities"].items()}

        adj = z["adj"]
        a, b = adj[:, 0], adj[:, 1]
        self.adj_a, self.adj_b = a.astype(np.int64), b.astype(np.int64)
        self.terrain = self._terrain()
        d = self._haversine(a, b)
        self.nbrs = [[] for _ in range(self.n_prov)]
        for p, q, km in zip(a.tolist(), b.tolist(), d.tolist()):
            self.nbrs[p].append((q, km))
            self.nbrs[q].append((p, km))
        self.coastal = np.zeros(self.n_prov, dtype=bool)
        self.sea_nbrs = [[] for _ in range(self.n_prov)]
        for p in range(self.n_land):
            s = [q for q, _ in self.nbrs[p] if q >= self.n_land]
            self.sea_nbrs[p] = s
            self.coastal[p] = bool(s)

    def _terrain(self):
        """0 равнина, 1 холмы, 2 горы — по теневому рельефу (data/relief.npz). Нет файла — всё равнина."""
        out = np.zeros(self.n_land, dtype=np.int8)
        try:
            rel = np.load(os.path.join(DATA, "relief.npz"))["relief"]
        except (OSError, KeyError, ValueError):
            return out
        if rel.shape != self.pid.shape:
            return out
        land = (self.pid >= 0) & (self.pid < self.n_land)
        r = rel[land].astype(np.float32)
        rough = np.abs(r - np.median(r))
        ids = self.pid[land]
        m = np.bincount(ids, weights=rough, minlength=self.n_land) / np.maximum(1, np.bincount(ids, minlength=self.n_land))
        out[m >= HILLS] = 1
        out[m >= MOUNTAINS] = 2
        return out

    def is_sea(self, p):
        return p >= self.n_land

    def _haversine(self, a, b):
        la1, la2 = np.radians(self.lat[a]), np.radians(self.lat[b])
        dlon = np.radians(self.lon[b] - self.lon[a])
        h = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin(dlon / 2) ** 2
        return np.maximum(5.0, 2 * 6371.0 * np.arcsin(np.sqrt(np.minimum(1.0, h))))

    def km(self, a, b):
        return float(self._haversine(np.array([a]), np.array([b]))[0])

    def province_at(self, x, y):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            return int(self.pid[x, y])
        return -1

    def path(self, start, goal, passable, sea_cost=4.0):
        """A* по провинциям. passable(p) решает, можно ли войти в p."""
        if start == goal:
            return []
        lat0, lon0 = math.radians(self.lat[goal]), self.lon[goal]

        def h(p):
            dl = math.radians(self.lon[p] - lon0)
            la = math.radians(self.lat[p])
            v = math.sin((la - lat0) / 2) ** 2 + math.cos(la) * math.cos(lat0) * math.sin(dl / 2) ** 2
            return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(v)))

        best = {start: 0.0}
        came = {}
        heap = [(h(start), 0.0, start)]
        while heap:
            _, g, p = heapq.heappop(heap)
            if p == goal:
                out = []
                while p != start:
                    out.append(p)
                    p = came[p]
                return out[::-1]
            if g > best.get(p, 1e18):
                continue
            for q, km in self.nbrs[p]:
                if q != goal and not passable(q):
                    continue
                if q == goal and not passable(q):
                    return None
                ng = g + km * (sea_cost if q >= self.n_land else 1.0)
                if ng < best.get(q, 1e18):
                    best[q] = ng
                    came[q] = p
                    heapq.heappush(heap, (ng + h(q), ng, q))
        return None
