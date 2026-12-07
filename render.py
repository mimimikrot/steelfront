"""Отрисовка карты: политическая заливка, границы, подписи, города, дивизии, флоты."""
import math
import os
from collections import deque

import numpy as np
import pygame
from scipy import ndimage

from settings import C_GOLD, DATA, GFX, SCREEN_H, SCREEN_W
import sprites
import ui
from units import rank

SHALLOW = np.array([58, 102, 146], dtype=np.float32)
DEEP = np.array([22, 44, 78], dtype=np.float32)
BORDER = np.array([22, 22, 26], dtype=np.uint8)
RELIEF_STRENGTH = 1.6
SEA_RELIEF = 0.9


def _shift_diff(a):
    """Пиксели, у которых сосед справа или снизу отличается."""
    e = np.zeros(a.shape, dtype=bool)
    e[:-1, :] |= a[:-1, :] != a[1:, :]
    e[:, :-1] |= a[:, :-1] != a[:, 1:]
    return e


class MapRenderer:
    def __init__(self, world):
        self.world = world
        W, H = world.w, world.h
        pid = world.pid
        self.land = (pid >= 0) & (pid < world.n_land)
        rng = np.random.default_rng(7)
        low = ndimage.zoom(rng.normal(0, 1, (W // 16 + 2, H // 16 + 2)), 16, order=1)[:W, :H]
        self.noise = (low * 4 + rng.normal(0, 1.3, (W, H))).astype(np.int16)
        water = ~self.land
        dist = ndimage.distance_transform_edt(water)
        t = np.clip(dist / 45.0, 0, 1)[..., None]
        sea = SHALLOW * (1 - t) + DEEP * t + (self.noise[..., None] * 0.35)
        sea_edge = _shift_diff(np.where(pid >= world.n_land, pid, -1)) & water
        sea[sea_edge] += 16
        self.base_flat = np.clip(sea, 0, 255).astype(np.uint8)
        rel = self._load_relief()
        self.base_relief = self.base_flat
        if rel is not None and "sea" in rel:
            ob = rel["sea"].astype(np.float32)
            lo, hi = np.percentile(ob[water], [2, 98])
            depth = 1 - np.clip((ob - lo) / max(1.0, hi - lo), 0, 1)
            t2 = np.clip(0.45 * t[..., 0] + 0.75 * depth - 0.1, 0, 1)[..., None]
            detail = (ob - ndimage.uniform_filter(ob, 15))[..., None] * SEA_RELIEF
            sea2 = SHALLOW * (1 - t2) + DEEP * t2 + detail + self.noise[..., None] * 0.2
            sea2[sea_edge] += 16
            self.base_relief = np.clip(sea2, 0, 255).astype(np.uint8)
        self.prov_edge = _shift_diff(pid) & self.land
        self.shade = self._relief_shade(rel)
        coast = np.zeros_like(self.land)
        coast[:-1] |= self.land[:-1] & water[1:]
        coast[1:] |= self.land[1:] & water[:-1]
        coast[:, :-1] |= self.land[:, :-1] & water[:, 1:]
        coast[:, 1:] |= self.land[:, 1:] & water[:, :-1]
        self.coast = coast
        xs = np.arange(W, dtype=np.int32)[:, None]
        ys = np.arange(H, dtype=np.int32)[None, :]
        self.stripe = ((xs + ys) // 4) % 2 == 0
        self.surf = pygame.Surface((W, H))
        self.small = None
        self.game = None
        self.mode = "political"
        self.fog = None
        self.booms = []
        self.flows = {}
        self.view_size = (SCREEN_W, SCREEN_H)
        self.zoom = 0.5
        self.cam_x = self.cam_y = 0.0
        self._scaled = None
        self._scaled_key = None
        self._version = 0
        self._small_version = -1
        self._labels = []
        self._labels_dirty = True
        self._outline_cache = {}
        self.cities = sorted(([p, c] for p, c in world.cities.items()), key=lambda pc: -pc[1]["pop"])

    def _load_relief(self):
        """Теневой рельеф Natural Earth (python fetch_assets.py relief). Нет файла — None."""
        try:
            z = np.load(os.path.join(DATA, "relief.npz"))
            rel = {k: z[k] for k in z.files if z[k].shape == self.land.shape}
        except (OSError, ValueError):
            return None
        return rel or None

    def _relief_shade(self, rel):
        if rel is None or "relief" not in rel:
            return None
        rel = rel["relief"]
        d = rel.astype(np.float32) - np.median(rel[self.land])
        mag = np.minimum(60, np.maximum(0, np.abs(d) - 5) * RELIEF_STRENGTH)
        return (np.sign(d) * mag).astype(np.int16)

    def _province_colors(self):
        W = self.world
        g = self.game
        n = W.n_land
        if g is None:
            from game import tag_color
            ne = [tag_color(c["tag"]) for c in W.countries]
            col = np.array(ne, dtype=np.int16)[W.prov_country[:n]]
            return col, col, np.zeros(n, dtype=bool)
        if self.mode == "factions":
            lut = []
            for t in g.tags:
                f = g.countries[t].faction
                lut.append(g.factions[f]["color"] if f else (120, 118, 110))
        else:
            lut = [g.countries[t].color for t in g.tags]
        lut = np.array(lut, dtype=np.int16)
        return lut[g.controller], lut[g.owner], g.controller != g.owner

    def _paint(self, x0, y0, x1, y1, ctrl_c, own_c, occ, owner_idx):
        """Перерисовать прямоугольник карты — по тем же формулам, что и полная перерисовка."""
        li, lp_all, stripe, a, b, sea, pos = self._full_static()
        x0e, y0e = max(0, x0 - 1), max(0, y0 - 1)
        x1e, y1e = min(self.world.w, x1 + 1), min(self.world.h, y1 + 1)
        pid = self.world.pid[x0e:x1e, y0e:y1e]
        land = self.land[x0e:x1e, y0e:y1e]
        flat = np.arange(x0e, x1e)[:, None] * self.world.h + np.arange(y0e, y1e)[None, :]
        out = sea[flat]
        k = pos[flat[land]]
        lp = lp_all[k]
        col = ctrl_c[lp]
        st = stripe[k] & occ[lp]
        col[st] = own_c[lp[st]]
        out[land] = np.clip(col * a[k] + b[k], 0, 255).astype(np.uint8)
        own_px = np.where(land, owner_idx[np.maximum(pid, 0)], -1)
        out[_shift_diff(own_px) & land] = BORDER
        arr = pygame.surfarray.pixels3d(self.surf)
        arr[x0:x1, y0:y1] = out[x0 - x0e:x0 - x0e + (x1 - x0), y0 - y0e:y0 - y0e + (y1 - y0)]
        del arr

    def _owner_idx(self):
        n = self.world.n_land
        out = np.full(self.world.n_prov, -1, dtype=np.int32)
        out[:n] = self.world.prov_country[:n] if self.game is None else self.game.owner
        return out

    def _full_static(self):
        """Всё, что не зависит от владельцев: пиксели суши, яркость рельефа, затемнение берегов и границ провинций.
        Считается один раз (и при переключении рельефа) — полная перерисовка тогда в ~10 раз быстрее."""
        key = (GFX["relief"], self.shade is not None)
        if getattr(self, "_fs_key", None) == key:
            return self._fs
        relief = GFX["relief"]
        land = self.land.ravel()
        li = np.flatnonzero(land)
        mult = np.ones(land.size, np.float32)
        mult[self.prov_edge.ravel()] *= 0.8
        mult[self.coast.ravel()] *= 0.55
        tiles = [p for p, c in self.world.cities.items() if c.get("tile")]
        if tiles:
            is_tile = np.zeros(self.world.n_prov, dtype=bool)
            is_tile[tiles] = True
            tpx = is_tile[np.maximum(self.world.pid, 0)] & self.land
            rim = tpx & ~ndimage.binary_erosion(tpx)
            mult[tpx.ravel()] *= 1.25
            mult[rim.ravel()] *= 0.5
        m = mult[li]
        noise = self.noise.ravel()[li].astype(np.float32)
        if relief and self.shade is not None:
            sh = self.shade.ravel()[li].astype(np.float32)
            a, b = (100 + sh) / 100, sh * 2 / 3 + noise / 2
        elif relief:
            a, b = np.ones_like(noise), noise
        else:
            a, b = np.ones_like(noise), np.zeros_like(noise)
        base = (self.base_relief if relief else self.base_flat).reshape(-1, 3)
        sea = np.clip(base * mult[:, None], 0, 255).astype(np.uint8)
        pos = np.full(land.size, -1, dtype=np.int32)
        pos[li] = np.arange(len(li), dtype=np.int32)
        self._fs = (li, self.world.pid.ravel()[li], self.stripe.ravel()[li], (a * m)[:, None], (b * m)[:, None], sea,
                    pos)
        self._fs_key = key
        return self._fs

    def _fog_colors(self, ctrl_c, own_c):
        if self.fog is None:
            return ctrl_c, own_c
        hid = ~self.fog[:len(ctrl_c)]
        ctrl_c, own_c = ctrl_c.copy(), own_c.copy()
        ctrl_c[hid] = ctrl_c[hid] * 2 // 5 + 50
        own_c[hid] = own_c[hid] * 2 // 5 + 50
        return ctrl_c, own_c

    def full_redraw(self):
        c, o, occ = self._province_colors()
        c, o = self._fog_colors(c, o)
        li, lp, stripe, a, b, sea, _ = self._full_static()
        col = c[lp]
        st = stripe & occ[lp]
        col[st] = o[lp[st]]
        img = sea.copy()
        img[li] = np.clip(col * a + b, 0, 255).astype(np.uint8)
        W = self.world
        img = img.reshape(W.w, W.h, 3)
        own_px = np.where(self.land, self._owner_idx()[np.maximum(W.pid, 0)], -1)
        img[_shift_diff(own_px) & self.land] = BORDER
        pygame.surfarray.pixels3d(self.surf)[:] = img
        self._version += 1
        self._labels_dirty = True

    def attach(self, game):
        if game is self.game and self.fog is None and self._version:
            return
        self.flows = {}
        self.game = game
        self.fog = None
        self.full_redraw()
        if game is not None:
            game.dirty.clear()
            game.dirty_all = False

    def set_mode(self, mode):
        self.mode = mode
        self.full_redraw()

    def update(self):
        g = self.game
        if g is None:
            return
        self._start_flows(g)
        if g.strikes:
            now = pygame.time.get_ticks() / 1000
            W = self.world
            self.booms += [(float(W.cx[p]), float(W.cy[p]), k, now) for p, k in g.strikes
                           if not g.player or g.can_see(g.player, p)]
            g.strikes.clear()
        bb = self.world.bbox
        if not g.dirty_all and len(g.dirty) > 30:
            d = np.fromiter(g.dirty, dtype=np.int64)
            area = ((bb[d, 2] - bb[d, 0]).astype(np.int64) * (bb[d, 3] - bb[d, 1])).sum()
            g.dirty_all = area > self.world.w * self.world.h // 5
        if g.dirty_all:
            g.dirty_all = False
            g.dirty.clear()
            self.full_redraw()
            return
        if not g.dirty:
            return
        c, o, occ = self._province_colors()
        c, o = self._fog_colors(c, o)
        oi = self._owner_idx()
        for p in g.dirty:
            x0, y0, x1, y1 = bb[p]
            self._paint(int(x0), int(y0), int(x1), int(y1), c, o, occ, oi)
        g.dirty.clear()
        self._version += 1
        self._labels_dirty = True

    def min_zoom(self):
        vw, vh = self.view_size
        return max(vw / self.world.w, vh / self.world.h)

    def clamp(self):
        self.zoom = max(self.min_zoom(), min(6.0, self.zoom))
        vw, vh = self.view_size
        self.cam_x = max(0.0, min(self.world.w - vw / self.zoom, self.cam_x))
        self.cam_y = max(0.0, min(self.world.h - vh / self.zoom, self.cam_y))

    def center_on(self, x, y, zoom=None):
        if zoom:
            self.zoom = zoom
        vw, vh = self.view_size
        self.cam_x = x - vw / self.zoom / 2
        self.cam_y = y - vh / self.zoom / 2
        self.clamp()

    def zoom_at(self, factor, sx, sy):
        mx, my = self.to_map(sx, sy)
        self.zoom *= factor
        self.clamp()
        self.cam_x = mx - sx / self.zoom
        self.cam_y = my - sy / self.zoom
        self.clamp()

    def pan(self, dx, dy):
        self.cam_x += dx / self.zoom
        self.cam_y += dy / self.zoom
        self.clamp()

    def to_map(self, sx, sy):
        return self.cam_x + sx / self.zoom, self.cam_y + sy / self.zoom

    def to_screen(self, x, y):
        return (x - self.cam_x) * self.zoom, (y - self.cam_y) * self.zoom

    def province_at_screen(self, sx, sy):
        return self.world.province_at(*self.to_map(sx, sy))

    def _map_image(self):
        vw, vh = self.view_size
        key = (round(self.cam_x, 2), round(self.cam_y, 2), round(self.zoom, 4), self._version, vw, vh)
        if key == self._scaled_key:
            return self._scaled
        sw, sh = vw / self.zoom, vh / self.zoom
        if self.zoom < 0.75:
            if self._small_version != self._version:
                self.small = pygame.transform.smoothscale(self.surf, (self.world.w // 2, self.world.h // 2))
                self._small_version = self._version
            src = self.small.subsurface(pygame.Rect(int(self.cam_x / 2), int(self.cam_y / 2),
                                                    max(1, min(int(sw / 2), self.small.get_width() - int(self.cam_x / 2))),
                                                    max(1, min(int(sh / 2), self.small.get_height() - int(self.cam_y / 2)))))
            img = pygame.transform.smoothscale(src, (vw, vh))
        else:
            x0, y0 = int(self.cam_x), int(self.cam_y)
            w = min(int(math.ceil(sw)) + 1, self.world.w - x0)
            h = min(int(math.ceil(sh)) + 1, self.world.h - y0)
            src = self.surf.subsurface(pygame.Rect(x0, y0, w, h))
            fx, fy = (self.cam_x - x0) * self.zoom, (self.cam_y - y0) * self.zoom
            src = src.copy()
            size = (int(w * self.zoom) + 1, int(h * self.zoom) + 1)
            if GFX["smooth"]:
                if self.zoom >= 1.6:
                    src = pygame.transform.scale2x(src)
                if self.zoom >= 3.5:
                    src = pygame.transform.scale2x(src)
                big = pygame.transform.smoothscale(src, size)
            else:
                big = pygame.transform.scale(src, size)
            img = pygame.Surface((vw, vh))
            img.blit(big, (-fx, -fy))
        self._scaled, self._scaled_key = img, key
        return img

    def draw(self, screen, game, selected=(), player=None, sel_prov=None, sel_fleet=None, hover=None,
             show_units=True):
        screen.blit(self._map_image(), (0, 0))
        if self.flows:
            self._draw_flows(screen)
        if hover is not None and hover >= 0:
            self._draw_outline(screen, hover, (255, 255, 255), 40)
        if sel_prov is not None and sel_prov >= 0:
            self._draw_outline(screen, sel_prov, (255, 230, 120), 70)
        if GFX["labels"]:
            self._draw_labels(screen)
        if GFX["cities"]:
            self._draw_cities(screen)
        if game is not None and game.__dict__.get("silo") is not None and self.zoom >= 1.2:
            for b in np.nonzero(game.silo)[0]:
                x, y = self.to_screen(float(self.world.cx[b]), float(self.world.cy[b]) + 6)
                if -20 < x < self.view_size[0] + 20 and -20 < y < self.view_size[1] + 20:
                    pts = [(x, y - 14), (x + 5, y - 4), (x + 5, y + 8), (x - 5, y + 8), (x - 5, y - 4)]
                    pygame.draw.polygon(screen, (20, 20, 24), [(px + 1, py + 1) for px, py in pts])
                    pygame.draw.polygon(screen, (235, 235, 240), pts)
                    pygame.draw.polygon(screen, (220, 60, 50), [(x - 5, y + 8), (x - 9, y + 12), (x - 5, y + 2)])
                    pygame.draw.polygon(screen, (220, 60, 50), [(x + 5, y + 8), (x + 9, y + 12), (x + 5, y + 2)])
        if game is not None and show_units:
            self._draw_fleets(screen, game, sel_fleet)
            self._draw_divisions(screen, game, selected, player)
        if self.booms:
            self._draw_booms(screen)

    def _draw_booms(self, screen):
        """Ракета падает сверху и взрывается; дроны — несколько маленьких вспышек."""
        now = pygame.time.get_ticks() / 1000
        self.booms = [b for b in self.booms if now - b[3] < 1.6]
        for x, y, kind, t0 in self.booms:
            sx, sy = self.to_screen(x, y)
            t = now - t0
            if kind == "missile":
                if t < 0.5:
                    k = t / 0.5
                    top = (sx - 160 * (1 - k), sy - 260 * (1 - k))
                    pygame.draw.line(screen, (255, 240, 200), (top[0] - 30, top[1] - 50), top, 3)
                    pygame.draw.circle(screen, (255, 200, 80), (int(top[0]), int(top[1])), 5)
                    continue
                k = (t - 0.5) / 1.1
                rad = int(10 + 50 * k)
                pygame.draw.circle(screen, (255, int(220 * (1 - k)) + 30, 40), (int(sx), int(sy)), rad)
                pygame.draw.circle(screen, (255, 250, 200), (int(sx), int(sy)), max(2, rad // 3))
                pygame.draw.circle(screen, (40, 30, 30), (int(sx), int(sy)), rad + 6, 3)
            else:
                for i in range(4):
                    k = t * 2.5 - i * 0.35
                    if 0 <= k < 1:
                        bx, by = sx + 18 * math.cos(i * 2.1), sy + 14 * math.sin(i * 2.7)
                        self._burst(screen, bx, by, i * 97)

    FLOW_TIME = 0.9
    FLOW_MAX = 60

    def _start_flows(self, g):
        """До перекраски запоминаем, как провинция выглядела; новый цвет потом «натекает» со стороны атакующего."""
        caps = getattr(g, "captures", None)
        if not caps:
            return
        W = self.world
        now = pygame.time.get_ticks() / 1000
        vw, vh = self.view_size
        for p, src in caps:
            if len(self.flows) >= self.FLOW_MAX or self.zoom < 0.9 or p in self.flows:
                continue
            if self.fog is not None and not self.fog[p]:
                continue
            x0, y0, x1, y1 = (int(v) for v in W.bbox[p])
            sx, sy = self.to_screen(x0, y0)
            ex, ey = self.to_screen(x1, y1)
            if ex < 0 or ey < 0 or sx > vw or sy > vh or x1 - x0 > 400 or y1 - y0 > 400:
                continue
            m = W.pid[x0:x1, y0:y1] == p
            old = pygame.surfarray.array3d(self.surf.subsurface(pygame.Rect(x0, y0, x1 - x0, y1 - y0)))
            dx, dy = float(W.cx[p] - W.cx[src]), float(W.cy[p] - W.cy[src])
            n = math.hypot(dx, dy) or 1.0
            xs = np.arange(x0, x1, dtype=np.float32)[:, None] - W.cx[src]
            ys = np.arange(y0, y1, dtype=np.float32)[None, :] - W.cy[src]
            f = (xs * dx + ys * dy) / n + self.noise[x0:x1, y0:y1] * 0.35
            lo, hi = f[m].min(), f[m].max()
            f = (f - lo) / max(1e-3, hi - lo)
            self.flows[p] = (x0, y0, m, old, f, now)
        caps.clear()

    def _draw_flows(self, screen):
        now = pygame.time.get_ticks() / 1000
        z = self.zoom
        for p, (x0, y0, m, old, f, t0) in list(self.flows.items()):
            t = (now - t0) / self.FLOW_TIME
            if t >= 1:
                del self.flows[p]
                continue
            t = t * t * (3 - 2 * t)
            keep = m & (f > t)
            edge = keep & (f < t + 0.07)
            w, h = m.shape
            rgba = np.zeros((h, w, 4), dtype=np.uint8)
            rgb = old.copy()
            rgb[edge] = (rgb[edge] * 0.45 + 140).astype(np.uint8)
            rgba[..., :3] = rgb.transpose(1, 0, 2)
            rgba[..., 3] = keep.T * 255
            surf = pygame.image.frombuffer(rgba.tobytes(), (w, h), "RGBA")
            sx, sy = self.to_screen(x0, y0)
            screen.blit(pygame.transform.scale(surf, (int(w * z) + 1, int(h * z) + 1)), (sx, sy))

    def _draw_outline(self, screen, p, color, alpha):
        key = (p, color, alpha)
        s = self._outline_cache.get(key)
        if s is None:
            x0, y0, x1, y1 = (int(v) for v in self.world.bbox[p])
            m = self.world.pid[x0:x1, y0:y1] == p
            edge = m & ~ndimage.binary_erosion(m)
            rgba = np.zeros((x1 - x0, y1 - y0, 4), dtype=np.uint8)
            rgba[m] = (*color, alpha)
            rgba[edge] = (*color, 255)
            s = pygame.image.frombuffer(np.ascontiguousarray(rgba.transpose(1, 0, 2)).tobytes(),
                                        (x1 - x0, y1 - y0), "RGBA").convert_alpha()
            if len(self._outline_cache) > 64:
                self._outline_cache.clear()
            self._outline_cache[key] = s
        x0, y0 = self.world.bbox[p][:2]
        sx, sy = self.to_screen(x0, y0)
        w, h = s.get_size()
        tw, th = max(1, int(w * self.zoom)), max(1, int(h * self.zoom))
        if tw > 4000 or th > 4000:
            return
        screen.blit(pygame.transform.scale(s, (tw, th)), (sx, sy))

    def draw_regions(self, screen, provs, color, alpha=90):
        """Подсветка многих провинций: только видимые на экране, заготовки кэшируются отдельно."""
        vw, vh = self.view_size
        bb = self.world.bbox
        cache = self.__dict__.setdefault("_region_cache", {})
        if len(cache) > 4000:
            cache.clear()
        for p in provs:
            x0, y0, x1, y1 = (int(v) for v in bb[p])
            sx, sy = self.to_screen(x0, y0)
            tw, th = max(1, int((x1 - x0) * self.zoom)), max(1, int((y1 - y0) * self.zoom))
            if sx > vw or sy > vh or sx + tw < 0 or sy + th < 0 or tw > 4000 or th > 4000:
                continue
            key = (p, color, alpha)
            s = cache.get(key)
            if s is None:
                m = self.world.pid[x0:x1, y0:y1] == p
                edge = m & ~ndimage.binary_erosion(m)
                rgba = np.zeros((x1 - x0, y1 - y0, 4), dtype=np.uint8)
                rgba[m] = (*color, alpha)
                rgba[edge] = (*color, 255)
                s = cache[key] = pygame.image.frombuffer(np.ascontiguousarray(rgba.transpose(1, 0, 2)).tobytes(),
                                                         (x1 - x0, y1 - y0), "RGBA").convert_alpha()
            screen.blit(pygame.transform.scale(s, (tw, th)), (sx, sy))

    def _compute_labels(self):
        self._labels = []
        g = self.game
        W = self.world
        if g is None:
            return
        n = W.n_land
        owner = g.owner
        seen = np.zeros(n, dtype=bool)
        best = {}
        for start in range(n):
            if seen[start]:
                continue
            o = owner[start]
            comp, q = [], deque([start])
            seen[start] = True
            while q:
                p = q.popleft()
                comp.append(p)
                for r, _ in W.nbrs[p]:
                    if r < n and not seen[r] and owner[r] == o:
                        seen[r] = True
                        q.append(r)
            area = int(W.px[comp].sum())
            if area > best.get(o, (0,))[0]:
                best[o] = (area, comp)
        for o, (area, comp) in best.items():
            c = g.countries[g.tags[o]]
            if not c.alive or area < 60:
                continue
            w = W.px[comp].astype(float)
            x = float((W.cx[comp] * w).sum() / w.sum())
            y = float((W.cy[comp] * w).sum() / w.sum())
            i = int(np.argmin((W.cx[comp] - x) ** 2 + (W.cy[comp] - y) ** 2))
            bx0, bx1 = W.bbox[comp, 0].min(), W.bbox[comp, 2].max()
            self._labels.append((c.name.upper(), float(W.cx[comp][i]), float(W.cy[comp][i]),
                                 math.sqrt(area) * 0.16, float(bx1 - bx0)))
        self._labels_dirty = False

    def _draw_labels(self, screen):
        if self.zoom > 2.6:
            return
        if self._labels_dirty:
            g = self.game
            key = g and (hash(g.owner.tobytes()), tuple(c.name for c in g.countries.values() if c.alive))
            if key != getattr(self, "_labels_key", 0):
                self._labels_key = key
                self._compute_labels()
            self._labels_dirty = False
        vw, vh = self.view_size
        for name, x, y, size, width in self._labels:
            px = size * self.zoom
            fs = int(min(46, px)) // 2 * 2
            if fs < 10:
                continue
            surf = ui.text_surf(name, fs, (20, 20, 20), bold=True)
            maxw = width * self.zoom * 0.9
            while surf.get_width() > maxw and fs > 10:
                fs -= 2
                surf = ui.text_surf(name, fs, (20, 20, 20), bold=True)
            if surf.get_width() > maxw * 1.3:
                continue
            sx, sy = self.to_screen(x, y)
            if -300 < sx < vw + 300 and -50 < sy < vh + 50:
                r = surf.get_rect(center=(sx, sy))
                light = ui.text_surf(name, fs, (235, 230, 215), bold=True)
                light.set_alpha(110)
                screen.blit(light, r.move(1, 1))
                surf.set_alpha(190)
                screen.blit(surf, r)

    def _draw_cities(self, screen):
        z = self.zoom
        if z < 0.9:
            return
        vw, vh = self.view_size
        g = self.game
        caps = {cc.capital for cc in g.countries.values() if cc.alive} if g is not None else None
        if g is not None:
            W = self.world
            for p in np.nonzero(g.city)[0].tolist():
                sx, sy = self.to_screen(W.cx[p] + 0.5, W.cy[p] + 0.5)
                if not (-30 < sx < vw + 30 and -30 < sy < vh + 30):
                    continue
                lv = int(g.city[p])
                t = int(6 + 2 * min(z, 3))
                tile = pygame.Rect(0, 0, t * 2 + 4, t * 2 + 4)
                tile.center = (sx, sy + 10)
                pygame.draw.rect(screen, (20, 20, 24), tile.inflate(4, 4), border_radius=4)
                pygame.draw.rect(screen, (196, 186, 160), tile, border_radius=3)
                for i in range(lv):
                    hx = tile.x + 2 + (i % 2) * (t + 1)
                    hy = tile.y + 2 + (i // 2) * (t + 1)
                    pygame.draw.rect(screen, (90, 70, 60), (hx, hy, t - 1, t - 1), border_radius=2)
        for p, c in self.cities:
            is_cap = p in caps if caps is not None else c["capital"]
            if not is_cap and (c["pop"] < 1_500_000 and z < 2.0 or c["pop"] < 400_000 and z < 3.2):
                continue
            sx, sy = self.to_screen(c["x"], c["y"])
            if not (-60 < sx < vw + 60 and -20 < sy < vh + 20):
                continue
            if is_cap:
                star = [(sx + rr * math.sin(i * math.pi / 5), sy - rr * math.cos(i * math.pi / 5))
                        for i, rr in zip(range(10), [8, 3.5] * 5)]
                pygame.draw.polygon(screen, C_GOLD, star)
                pygame.draw.polygon(screen, (20, 20, 20), star, 1)
            else:
                pygame.draw.circle(screen, (20, 20, 20), (sx, sy), 3)
                pygame.draw.circle(screen, (240, 240, 230), (sx, sy), 2)
            if z >= 1.6 or is_cap:
                size = 13 if not is_cap else 14
                ui.draw_text(screen, c["name"], (sx + 6, sy - 9), size, (245, 242, 230), shadow=True)

    def div_pos(self, game, d):
        W = self.world
        x, y = float(W.cx[d.prov]), float(W.cy[d.prov])
        if d.path and d.leg > 0:
            n = d.path[0]
            t = min(1.0, d.progress / d.leg)
            x += (float(W.cx[n]) - x) * t
            y += (float(W.cy[n]) - y) * t
        return self.to_screen(x + 0.5, y + 0.5)

    def marker_size(self):
        z = self.zoom
        if z < 1.1:
            return 0, 0
        w = int(min(56, 16 + z * 7))
        return w, int(w * 0.72)

    def hidden(self, game):
        """Функция «эта чужая дивизия/флот скрыты туманом?» (хардкор)."""
        fog = self.fog
        if fog is None or not game.player:
            return lambda owner, prov: False
        side = game.friends()
        return lambda owner, prov: owner not in side and not fog[prov]

    def _draw_divisions(self, screen, game, selected, player):
        vw, vh = self.view_size
        W = self.world
        mw, mh = self.marker_size()
        sel_paths = []
        attacks = []
        hid = self.hidden(game)
        for d in game.divisions.values():
            if hid(d.owner, d.prov):
                continue
            sx, sy = self.div_pos(game, d)
            if not (-40 < sx < vw + 40 and -40 < sy < vh + 40):
                continue
            col = game.countries[d.owner].color
            is_sel = d.id in selected
            if d.attacking is not None:
                tx, ty = self.to_screen(W.cx[d.attacking] + 0.5, W.cy[d.attacking] + 0.5)
                attacks.append((sx, sy, tx, ty, d.owner == player))
            if is_sel and d.path:
                sel_paths.append((sx, sy, d.path))
            if mw == 0:
                pygame.draw.circle(screen, (10, 10, 10), (sx, sy), 5)
                pygame.draw.circle(screen, (255, 230, 90) if is_sel else col, (sx, sy), 4)
                continue
            r = pygame.Rect(0, 0, mw, mh)
            r.center = (sx, sy)
            if is_sel:
                pygame.draw.rect(screen, (255, 230, 90), r.inflate(8, 14).move(0, 3), 3, border_radius=10)
            screen.blit(sprites.marker("ship" if d.prov >= W.n_land else d.utype, col, mw, mh), r)
            if mw >= 38:
                ui.flag(screen, (r.x - 3, r.y - 4, 15, 10), col, d.owner)
            s = game.countries[d.owner].stats(d.utype)
            bw = mw - 8
            bx, by = r.x + 4, r.bottom + 2
            pygame.draw.rect(screen, (10, 10, 10), (bx - 1, by, bw + 2, 8), border_radius=2)
            pygame.draw.rect(screen, (90, 220, 90), (bx, by + 1, int(bw * max(0, d.hp) / s["hp"]), 3))
            pygame.draw.rect(screen, (250, 210, 60), (bx, by + 4, int(bw * max(0, d.org) / s["org"]), 3))
            rk = rank(d.xp)
            for i in range(rk):
                cx, cy = r.right - 5, r.y + 4 + i * 5
                pygame.draw.lines(screen, (10, 10, 10), False, [(cx - 5, cy - 1), (cx, cy + 4), (cx + 5, cy - 1)], 4)
                pygame.draw.lines(screen, C_GOLD, False, [(cx - 4, cy), (cx, cy + 3), (cx + 4, cy)], 2)
        for sx, sy, path in sel_paths:
            pts = [(sx, sy)] + [self.to_screen(W.cx[p] + 0.5, W.cy[p] + 0.5) for p in path]
            if len(pts) > 1:
                pygame.draw.lines(screen, (250, 250, 250), False, pts, 2)
                ex, ey = pts[-1]
                pygame.draw.circle(screen, (250, 250, 250), (int(ex), int(ey)), 4)
        for sx, sy, tx, ty, mine in attacks:
            color = (255, 80, 60) if mine else (255, 170, 60)
            mx, my = sx + (tx - sx) * 0.6, sy + (ty - sy) * 0.6
            pygame.draw.line(screen, color, (sx, sy), (mx, my), 3)
            self._arrowhead(screen, sx, sy, mx, my, color)
            if GFX["effects"]:
                self._burst(screen, tx, ty, hash((int(sx), int(sy))) % 1000)

    @staticmethod
    def _arrowhead(screen, x0, y0, x1, y1, color):
        a = math.atan2(y1 - y0, x1 - x0)
        pts = [(x1, y1), (x1 - 9 * math.cos(a - 0.5), y1 - 9 * math.sin(a - 0.5)),
               (x1 - 9 * math.cos(a + 0.5), y1 - 9 * math.sin(a + 0.5))]
        pygame.draw.polygon(screen, color, pts)

    @staticmethod
    def _burst(screen, x, y, seed):
        """Мигающий «взрыв» на месте боя."""
        t = (pygame.time.get_ticks() + seed * 7) % 700 / 700.0
        rad = 5 + 9 * t
        pts = []
        for i in range(16):
            a = i * math.pi / 8
            rr = rad * (1.0 if i % 2 == 0 else 0.5)
            pts.append((x + rr * math.cos(a), y + rr * math.sin(a)))
        pygame.draw.polygon(screen, (255, 120 + int(100 * (1 - t)), 40), pts)
        pygame.draw.circle(screen, (255, 245, 180), (int(x), int(y)), max(2, int(rad * 0.35)))

    def fleet_pos(self, f):
        W = self.world
        x, y = float(W.cx[f.zone]), float(W.cy[f.zone])
        if f.path and f.leg > 0:
            n = f.path[0]
            t = min(1.0, f.progress / f.leg)
            x += (float(W.cx[n]) - x) * t
            y += (float(W.cy[n]) - y) * t
        return self.to_screen(x + 0.5, y + 0.5)

    def _draw_fleets(self, screen, game, sel_fleet):
        vw, vh = self.view_size
        offs = {}
        hid = self.hidden(game)
        for f in game.fleets.values():
            if hid(f.owner, f.zone):
                continue
            sx, sy = self.fleet_pos(f)
            k = offs.get(f.zone, 0)
            offs[f.zone] = k + 1
            sy += k * 30
            if not (-40 < sx < vw + 40 and -40 < sy < vh + 40):
                continue
            col = game.countries[f.owner].color
            r = pygame.Rect(0, 0, 40, 28)
            r.center = (sx, sy)
            screen.blit(sprites.marker("ship", col, 40, 28), r)
            badge = pygame.Rect(r.right - 10, r.y - 6, 18, 16)
            pygame.draw.rect(screen, (10, 12, 18), badge, border_radius=7)
            ui.draw_text(screen, str(len(f.ships)), badge.center, 12, (255, 255, 255), bold=True, anchor="center")
            if f.id == sel_fleet:
                pygame.draw.rect(screen, (255, 230, 90), r.inflate(8, 8), 3, border_radius=10)
                if f.path:
                    W = self.world
                    pts = [(sx, sy)] + [self.to_screen(W.cx[p] + 0.5, W.cy[p] + 0.5) for p in f.path]
                    pygame.draw.lines(screen, (180, 220, 255), False, pts, 2)

    def pick_division(self, game, sx, sy, prefer=None):
        mw, mh = self.marker_size()
        rx, ry = max(6, mw // 2 + 2), max(5, mh // 2 + 4)
        best, bd = None, 1e9
        hid = self.hidden(game)
        for d in game.divisions.values():
            if hid(d.owner, d.prov):
                continue
            x, y = self.div_pos(game, d)
            if abs(x - sx) <= rx and abs(y - sy) <= ry:
                dd = (x - sx) ** 2 + (y - sy) ** 2 - (1e6 if d.owner == prefer else 0)
                if dd < bd:
                    best, bd = d, dd
        return best

    def pick_fleet(self, game, sx, sy):
        offs = {}
        hid = self.hidden(game)
        for f in game.fleets.values():
            if hid(f.owner, f.zone):
                continue
            x, y = self.fleet_pos(f)
            k = offs.get(f.zone, 0)
            offs[f.zone] = k + 1
            if abs(x - sx) <= 22 and abs(y + k * 30 - sy) <= 15:
                return f
        return None

    def divisions_in_rect(self, game, rect, owner):
        return [d.id for d in game.divisions.values()
                if d.owner == owner and rect.collidepoint(self.div_pos(game, d))]

