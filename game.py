import colorsys
import datetime
import math
import os
import pickle
import random
import zlib
from collections import defaultdict, deque

import numpy as np

import ai
import formables
import generals
from country import (BUILD, CITY_INCOME, CITY_MAX, CITY_MP, FORT_MAX, MAX_CAP_MOVES, UPKEEP_DIV, UPKEEP_SHIP,
                     Country)
from scenarios import SCENARIOS
from settings import SAVES
from techs import TECHS
from units import LAND, NAVAL, STRIKE, Division, Fleet, Ship, vet_mult
from worldmap import TERRAIN

DIFFICULTY = {"easy": ("Лёгкая", 1.25, 0.9), "normal": ("Нормальная", 1.0, 1.0),
              "hard": ("Сложная", 1.0, 1.2), "hardcore": ("Хардкор", 1.0, 1.25)}

SEA_SPEED_LAND = 12.0


def tag_color(tag):
    h = (zlib.crc32(tag.encode()) % 1000) / 1000.0
    s = 0.40 + (zlib.crc32((tag + "s").encode()) % 100) / 300.0
    v = 0.62 + (zlib.crc32((tag + "v").encode()) % 100) / 380.0
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


def absorb(hits, defense):
    if hits <= defense:
        return hits * 0.1
    return defense * 0.1 + (hits - defense) * 0.4


class Game:
    alliances = frozenset()
    captures = ()
    strikes = ()
    difficulty = "normal"
    humans = frozenset()
    _vis_hour, _vis = -1, None
    def __init__(self, world, mode, seed=None):
        self.world = world
        self.mode = mode
        self.date = datetime.datetime(*self.sc["date"])
        self.start_date = self.date
        self.hour = 0
        self.rng = random.Random(seed)
        self.player = None
        self.auto_front = True
        self.messages = deque(maxlen=80)
        self.countries = {}
        self.tags = []
        self.divisions = {}
        self.fleets = {}
        self.prov_units = defaultdict(list)
        self.active = set()
        self.enemies = defaultdict(set)
        self.factions = {}
        self.alliances = set()
        self.generals = {}
        self.plans = {}
        self.events = list(self.sc["events"])
        self.news = []
        self.next_id = 1
        self.dirty = set()
        self.dirty_all = True
        self.over = None
        self.fought = set()
        self.strikes = deque(maxlen=50)
        self.captures = deque(maxlen=100)
        self.by_owner = {}
        self._setup()

    @property
    def sc(self):
        return SCENARIOS[self.mode]

    def _setup(self):
        W, sc = self.world, self.sc
        meta = W.countries
        n_land = W.n_land
        groups = defaultdict(list)
        for i, c in enumerate(meta):
            groups[c["sov"]].append(i)
        base = [c["tag"] for c in meta]
        for sov, idxs in groups.items():
            if len(idxs) < 2 or sov == "IS1":
                continue
            main = next((i for i in idxs if meta[i]["tag"] == sov), max(idxs, key=lambda i: meta[i]["pop"]))
            for i in idxs:
                base[i] = meta[main]["tag"]
        remap = {t: owner for owner, lst in sc["merge"].items() for t in lst}
        puppets = sc.get("puppets", {})
        for pt, pd in puppets.items():
            remap.pop(pt, None)
            for m in pd.get("members", ()):
                if m != pt:
                    remap[m] = pt

        def resolve(t):
            for _ in range(6):
                if t not in remap:
                    break
                t = remap[t]
            return t

        ne_tag = np.array([c["tag"] for c in meta])[W.prov_country[:n_land]]
        owner_tag = [resolve(base[W.prov_country[p]]) for p in range(n_land)]
        split_done = np.zeros(n_land, dtype=bool)
        for src, dst, lo0, lo1, la0, la1 in sc["split"]:
            m = (ne_tag == src) & ~split_done & (W.lon[:n_land] >= lo0) & (W.lon[:n_land] <= lo1) \
                & (W.lat[:n_land] >= la0) & (W.lat[:n_land] <= la1)
            for p in np.nonzero(m)[0]:
                owner_tag[p] = dst
            split_done |= m

        meta_by_tag = {c["tag"]: c for c in meta}
        self.tags = sorted(set(owner_tag))
        idx = {t: i for i, t in enumerate(self.tags)}
        majors = set(sc["majors"]) | {t for t, n in sc["nations"].items() if "civ" in n}
        for t in self.tags:
            nat = sc["nations"].get(t) or sc["new"].get(t) or puppets.get(t) or {}
            name = nat.get("name") or meta_by_tag.get(t, {}).get("name", t)
            color = tuple(nat.get("color") or tag_color(t))
            self.countries[t] = Country(t, idx[t], name, color, t in majors)
        for pt, pd in puppets.items():
            if pt in self.countries and pd["overlord"] in self.countries:
                self.countries[pt].overlord = pd["overlord"]
        self.owner = np.array([idx[t] for t in owner_tag], dtype=np.int16)
        self.controller = self.owner.copy()

        self.vp = np.zeros(n_land, dtype=np.int32)
        for p, c in W.cities.items():
            self.vp[p] = 1 + int(2 * max(0.0, math.log10(max(c["pop"], 1)) - 4))
        base_of = {c["tag"]: b for c, b in zip(meta, base)}
        cont = {c["tag"]: c["continent"] for c in meta}

        def integral(t, owner):
            return t == owner or base_of.get(t) == owner or cont.get(t) == cont.get(owner, cont.get(t))

        self._integral = integral
        colony = np.array([not integral(ne_tag[p], owner_tag[p]) for p in range(n_land)])
        self.vp[colony] = (self.vp[colony] + 1) // 2
        self.core = ~colony

        for c in self.countries.values():
            own = np.nonzero(self.owner == c.idx)[0]
            caps = [p for p in own if p in W.cities and W.cities[p]["capital"] and W.cities[p]["tag"] == c.tag]
            if not caps:
                caps = [p for p in own if p in W.cities and ne_tag[p] == c.tag]
            if not caps:
                caps = [p for p in own if p in W.cities]
            if caps:
                c.capital = max(caps, key=lambda p: W.cities[p]["pop"])
            else:
                c.capital = int(own[np.argmax(W.area[own])])
            self.vp[c.capital] += 10

        self._setup_industry(ne_tag, meta_by_tag, base)
        del self._integral

        year = sc["tech_year"]
        for c in self.countries.values():
            lim = year if c.major else year - sc["minor_lag"]
            c.techs = {t["id"] for t in TECHS.values() if t["year"] <= lim}
            c.techs |= {"inf1", "art1", "dd1"}
            sp = sc["nations"].get(c.tag, {}).get("spirit")
            c.spirit = (sp[0], dict(sp[1])) if sp else None
            c.recompute_bonus()

        for name, f in sc["factions"].items():
            mem = {t for t in f["members"] if t in self.countries and not self.countries[t].overlord}
            self.factions[name] = {"color": tuple(f["color"]), "members": mem}
            for t in mem:
                self.countries[t].faction = name
        for c in self.countries.values():
            if c.overlord:
                c.faction = self.countries[c.overlord].faction
                if c.faction:
                    self.factions[c.faction]["members"].add(c.tag)
        for a, b in sc["wars"]:
            if a in self.countries and b in self.countries:
                self.declare_war(a, b, quiet=True)

        self._setup_armies(ne_tag)
        self._recount()
        generals.make(self)
        for c in self.countries.values():
            c.money = 300.0 + 10 * c.civ
        self.notify(None, f"{sc['title']}: {self.date:%d.%m.%Y}", (230, 200, 120))

    def _setup_industry(self, ne_tag, meta_by_tag, base):
        W, sc, n_land = self.world, self.sc, self.world.n_land
        self.civ = np.zeros(n_land, dtype=np.int16)
        self.mil = np.zeros(n_land, dtype=np.int16)
        self.dock = np.zeros(n_land, dtype=np.int16)
        self.fort = np.zeros(n_land, dtype=np.int8)
        self.city = np.zeros(n_land, dtype=np.int8)
        self.silo = np.zeros(n_land, dtype=np.int8)
        weight = np.full(n_land, 0.25)
        for p, c in W.cities.items():
            weight[p] = 1.0 + math.sqrt(max(c["pop"], 1)) / 600.0
        modern = self.mode == "modern"
        for c in self.countries.values():
            own = np.nonzero(self.owner == c.idx)[0]
            if len(own) == 0:
                c.alive = False
                continue
            core = self.core[own]
            w = weight[own] * np.where(core, 3.0, sc["colony"])
            pop = 0.0
            civ = mil = dock = 0.0
            for t in set(ne_tag[own].tolist()):
                m = meta_by_tag.get(t)
                if not m:
                    continue
                frac = float((ne_tag[own] == t).sum()) / max(1, int((ne_tag == t).sum()))
                f = frac * (1.0 if self._integral(t, c.tag) else sc["colony"])
                pop += m["pop"] * f
                if modern:
                    ci = m["gdp"] / 45000.0
                else:
                    ci = m["pop"] / 9e6 * sc["industry_scale"]
                civ += ci * f
                mil += ci * f * (0.25 if modern else 0.5)
                dock += ci * f * 0.1
            nat = sc["nations"].get(c.tag, {})
            civ = max(1, int(round(nat.get("civ", min(civ, 60)))))
            mil = int(round(nat.get("mil", min(mil, 25))))
            dock = int(round(nat.get("dock", min(dock, 6))))
            self._spread(self.civ, own, w, civ)
            self._spread(self.mil, own, w, mil)
            coast = own[W.coastal[own]]
            if len(coast) and dock:
                self._spread(self.dock, coast, weight[coast] * np.where(
                    self.core[coast], 3.0, sc["colony"]), dock)
            c.pop = pop
            c.manpower = pop / 1000.0 * 0.025 * sc["mp_scale"]
            c.mp_gain = pop / 1000.0 * 0.00005 * sc["mp_scale"]

    @staticmethod
    def _spread(arr, provs, w, total):
        if total <= 0 or len(provs) == 0:
            return
        k = min(len(provs), 40)
        top = np.argsort(-w)[:k]
        share = w[top] / w[top].sum() * total
        n = np.floor(share).astype(int)
        rest = total - n.sum()
        for i in np.argsort(-(share - n))[:rest]:
            n[i] += 1
        np.add.at(arr, provs[top], n)

    def _setup_armies(self, ne_tag):
        W, sc = self.world, self.sc
        for c in self.countries.values():
            if not c.alive:
                continue
            own = np.nonzero(self.owner == c.idx)[0]
            nat = sc["nations"].get(c.tag) or sc["puppets"].get(c.tag) or {}
            core_pop = getattr(c, "pop", 0)
            n = nat.get("divs") or int(np.clip(round(core_pop / 2.5e6 * (0.6 if self.mode == "modern" else 1.0)),
                                               2, 40))
            n = max(1, min(n, int(len(own) * 0.85)))
            mix = {u: w for u, w in nat.get("mix", sc["mix"]).items() if c.has_unit(u)} or {"infantry": 1}
            types = self.rng.choices(list(mix), weights=list(mix.values()), k=n)
            for p, ut in zip(self._deploy_spots(c, n), types):
                self._new_division(c, ut, p)
            ships = sc["ships"].get(c.tag)
            if ships is None and self.dock[own].sum() > 0:
                d = int(self.dock[own].sum())
                ships = {"destroyer": min(6, 2 * d)}
                if c.has_unit("submarine"):
                    ships["submarine"] = min(4, d)
            for st, k in (ships or {}).items():
                for _ in range(k):
                    if c.has_unit(st):
                        self.spawn_ship(c, st, quiet=True)

    def _deploy_spots(self, c, n):
        own_set = set(np.nonzero(self.owner == c.idx)[0].tolist())
        W = self.world
        order, seen, q = [], {c.capital}, deque([c.capital])
        while q:
            p = q.popleft()
            order.append(p)
            for r, _ in W.nbrs[p]:
                if r in own_set and r not in seen:
                    seen.add(r)
                    q.append(r)
        main = order
        rest = [p for p in own_set if p not in seen]
        enemy_idx = {self.countries[t].idx for t in self.enemies[c.tag]}
        front = [p for p in main if any(r < W.n_land and self.owner[r] in enemy_idx for r, _ in W.nbrs[p])]
        fs = set(front)
        spots = front[: int(n * 0.65)] + [p for p in main if p not in fs] + rest
        return spots[:n]

    def notify(self, tag, text, color=(220, 220, 220)):
        if tag is None or tag == self.player or (self.player and tag in self.enemies.get(self.player, ())):
            self.messages.append((self.date, text, color))
        for t in (self.humans if tag is None else (tag,) if tag in self.humans else ()):
            self.msg_seq = self.__dict__.get("msg_seq", 0) + 1
            self.__dict__.setdefault("inbox", {}).setdefault(t, deque(maxlen=40)).append(
                (self.msg_seq, self.date, text, color))

    def ctag(self, p):
        return self.tags[self.controller[p]]

    def otag(self, p):
        return self.tags[self.owner[p]]

    def at_war(self, a, b):
        return b in self.enemies.get(a, ())

    def boss(self, t):
        return self.countries[t].overlord or t

    def bloc(self, t):
        b = self.boss(t)
        return {b} | {x for x, c in self.countries.items() if c.overlord == b and c.alive}

    def allied(self, a, b):
        if a == b or self.boss(a) == self.boss(b):
            return True
        if frozenset((self.boss(a), self.boss(b))) in self.alliances:
            return True
        fa = self.countries[a].faction
        return fa is not None and fa == self.countries[b].faction

    def can_enter(self, tag, p):
        if p >= self.world.n_land:
            return True
        t = self.ctag(p)
        return t == tag or self.allied(tag, t) or self.at_war(tag, t)

    def _diplo_changed(self):
        self.__dict__.pop("_enter", None)

    def enterable(self, tag):
        cache = self.__dict__.setdefault("_enter", {})
        hit = cache.get(tag)
        if hit and hit[0] == self.hour:
            return hit[1]
        allow = [c.idx for t, c in self.countries.items() if t == tag or self.allied(tag, t) or self.at_war(tag, t)]
        ok = np.isin(self.controller, allow).tolist()
        cache[tag] = (self.hour, ok)
        return ok

    def enemy_in(self, p, tag):
        for i in self.prov_units.get(p, ()):
            d = self.divisions[i]
            if self.at_war(tag, d.owner):
                return d
        return None

    def stationed(self, p, exclude=None):
        return [i for i in self.prov_units.get(p, ()) if i != exclude and not self.divisions[i].path]

    def free_near(self, start, tag, exclude=None, limit=600):
        W = self.world
        seen, q = {start}, deque([start])
        while q and len(seen) < limit:
            p = q.popleft()
            if p < W.n_land and self.allied(tag, self.ctag(p)) and \
                    not [i for i in self.prov_units.get(p, ()) if i != exclude]:
                return p
            for r, _ in W.nbrs[p]:
                if r not in seen and r < W.n_land and self.allied(tag, self.ctag(r)):
                    seen.add(r)
                    q.append(r)
        return None

    def _recount(self):
        n = len(self.tags)
        ctrl = self.controller
        occ = np.where(self.owner == ctrl, 1.0, 0.3)
        civ = np.bincount(ctrl, weights=self.civ * occ, minlength=n)
        mil = np.bincount(ctrl, weights=self.mil * occ, minlength=n)
        dock = np.bincount(ctrl, weights=self.dock * occ, minlength=n)
        for c in self.countries.values():
            c.civ, c.mil, c.dock = int(civ[c.idx]), int(mil[c.idx]), int(dock[c.idx])
        by = defaultdict(list)
        for d in self.divisions.values():
            by[d.owner].append(d)
        self.by_owner = by

    def _new_division(self, c, utype, prov):
        s = c.stats(utype)
        d = Division(self.next_id, c.tag, utype, prov, s["hp"], s["org"])
        self.next_id += 1
        self.divisions[d.id] = d
        self.prov_units[prov].append(d.id)
        return d

    def spawn_division(self, c, utype):
        start = c.capital if self.controller[c.capital] == c.idx else None
        if start is None:
            own = np.nonzero((self.owner == c.idx) & (self.controller == c.idx))[0]
            if len(own) == 0:
                return False
            start = int(own[np.argmax(self.vp[own])])
        p = self.free_near(start, c.tag)
        if p is None:
            own = np.nonzero((self.owner == c.idx) & (self.controller == c.idx))[0]
            own = [q for q in own.tolist() if not self.prov_units.get(q)]
            if not own:
                return False
            p = min(own, key=lambda q: (self.world.lon[q] - self.world.lon[start]) ** 2
                    + (self.world.lat[q] - self.world.lat[start]) ** 2)
        self._new_division(c, utype, p)
        if self.human(c.tag):
            self.notify(c.tag, f"Сформирована {LAND[utype]['name'].lower()} дивизия", (150, 220, 150))
        return True

    def order_move(self, div_ids, target):
        W = self.world
        ds = [self.divisions[i] for i in div_ids if i in self.divisions]
        if not ds:
            return 0
        tag = ds[0].owner
        return sum(1 for d in ds if self.set_path(d, target))

    def set_path(self, d, goal, allow_sea=True):
        W = self.world
        c = self.countries[d.owner]
        has_navy = c.dock > 0 or any(f.owner == d.owner for f in self.fleets.values())

        ok = self.enterable(d.owner)
        sea = allow_sea and has_navy

        def passable(p):
            return sea if p >= W.n_land else ok[p]

        if goal == d.prov:
            d.path = []
            return True
        path = W.path(d.prov, goal, passable)
        if not path:
            return False
        if d.path and d.progress > 0 and path[0] == d.path[0]:
            pass
        else:
            d.progress = 0.0
        d.path = path
        d.leg = self.leg_len(d.owner, d.prov, path[0])
        d.attacking = None
        self.active.add(d.id)
        return True

    def leg_len(self, owner, a, b):
        W = self.world
        km = W.km(a, b)
        if b < W.n_land:
            km *= TERRAIN[W.terrain[b]][3]
        if a >= W.n_land and b < W.n_land:
            km *= 6
        if b < W.n_land and self.at_war(owner, self.ctag(b)):
            f = 0.45

            def hostile(r):
                if r >= W.n_land:
                    return False
                for i in self.prov_units.get(r, ()):
                    e = self.divisions[i]
                    if self.at_war(owner, e.owner) and e.org > 0.3 * self.countries[e.owner].stats(e.utype)["org"]:
                        return True
                return False

            ring = [r for r, _ in W.nbrs[b] if r != a and r < W.n_land]
            if any(hostile(r) for r in ring):
                f = 0.2
            elif any(hostile(r2) for r in ring for r2, _ in W.nbrs[r] if r2 not in (a, b)):
                f = 0.3
            km /= f
        return km

    @property
    def plan(self):
        return self.plan_of(self.player)

    def plan_of(self, tag):
        return self.__dict__.setdefault("plans", {}).setdefault(
            tag, {"targets": set(), "divs": set(), "active": False, "arrows": []})

    def auto_on(self, tag):
        return self.auto_front if tag == self.player else self.__dict__.get("auto_fronts", {}).get(tag, True)

    def set_auto_front(self, tag, on):
        if tag == self.player:
            self.auto_front = on
        else:
            self.__dict__.setdefault("auto_fronts", {})[tag] = on

    def order_front(self, div_ids, enemy):
        W, n = self.world, self.world.n_land
        ds = [self.divisions[i] for i in div_ids if i in self.divisions and self.divisions[i].prov < n]
        if not ds or enemy not in self.countries:
            return 0
        tag = ds[0].owner
        mine = np.isin(self.controller, [c.idx for t, c in self.countries.items() if self.allied(tag, t)])
        foe = np.isin(self.controller, [c.idx for t, c in self.countries.items() if self.boss(t) == self.boss(enemy)])
        a, b = W.adj_a, W.adj_b
        land = (a < n) & (b < n)
        a, b = a[land], b[land]
        front = np.zeros(n, dtype=bool)
        front[a[mine[a] & foe[b]]] = True
        front[b[mine[b] & foe[a]]] = True
        fp = np.nonzero(front)[0]
        if not len(fp):
            return 0
        xs, ys = W.cx[fp].astype(float), W.cy[fp].astype(float)
        axis = np.array([1.0, 0.0])
        if len(fp) > 1:
            axis = np.linalg.eigh(np.cov(np.vstack([xs, ys])))[1][:, -1]
        fp = fp[np.argsort(xs * axis[0] + ys * axis[1])]
        k = len(ds)
        slots = [int(fp[i % len(fp)]) for i in range(k)] if k >= len(fp) else             [int(fp[round(i * (len(fp) - 1) / max(1, k - 1))]) for i in range(k)]
        slots.sort(key=lambda p: W.cx[p] * axis[0] + W.cy[p] * axis[1])
        ds.sort(key=lambda d: W.cx[d.prov] * axis[0] + W.cy[d.prov] * axis[1])
        return sum(1 for d, p in zip(ds, slots) if self.set_path(d, p))

    def human(self, tag):
        return tag == self.player or tag in self.humans

    def stop_units(self, div_ids, fid=None):
        for i in div_ids:
            d = self.divisions.get(i)
            if d:
                d.path, d.attacking = [], None
        f = self.fleets.get(fid)
        if f:
            f.path = []

    def _halt(self, d):
        d.path = []
        d.attacking = None
        if d.prov >= self.world.n_land:
            self._evict(d)

    def assign_path(self, d, path):
        if not (d.path and d.path[0] == path[0]):
            d.progress = 0.0
        d.path = list(path)
        d.leg = self.leg_len(d.owner, d.prov, path[0])
        d.attacking = None
        self.active.add(d.id)

    def _remove_div(self, d, reason=None):
        lst = self.prov_units.get(d.prov)
        if lst and d.id in lst:
            lst.remove(d.id)
        self.divisions.pop(d.id, None)
        self.active.discard(d.id)
        if reason:
            self.notify(d.owner, f"{LAND[d.utype]['name']} дивизия ({self.countries[d.owner].name}) {reason}",
                        (240, 120, 100) if d.owner == self.player else (200, 200, 140))

    def _relocate(self, d, p):
        lst = self.prov_units.get(d.prov)
        if lst and d.id in lst:
            lst.remove(d.id)
        d.prov = p
        if p < self.world.n_land:
            self.prov_units[p].append(d.id)

    def _move(self, d):
        W = self.world
        if not d.path:
            self.active.discard(d.id)
            return
        nxt = d.path[0]
        if nxt < W.n_land:
            if self.enemy_in(nxt, d.owner):
                d.attacking = nxt
                return
            if not self.can_enter(d.owner, nxt):
                self._halt(d)
                return
        if d.attacking is not None:
            d.attacking = None
            frac = d.progress / d.leg if d.leg else 0.0
            d.leg = self.leg_len(d.owner, d.prov, nxt)
            d.progress = frac * d.leg
        s = self.countries[d.owner].stats(d.utype)
        if d.prov >= W.n_land or nxt >= W.n_land:
            spd = SEA_SPEED_LAND
        else:
            spd = s["speed"] * (0.5 + 0.5 * min(1.0, d.org / max(1, s["org"])))
            spd *= generals.speed_mult(generals.get(self, d), d.utype)
        d.progress += spd
        if d.progress < d.leg:
            return
        was_sea = d.prov >= W.n_land
        came_from = d.prov
        self._relocate(d, nxt)
        d.from_sea = was_sea
        d.path.pop(0)
        d.progress = 0.0
        if nxt < W.n_land:
            self._capture(nxt, d.owner, came_from)
        if d.path:
            d.leg = self.leg_len(d.owner, nxt, d.path[0])
        else:
            self.active.discard(d.id)
            if nxt < W.n_land and not self.human(d.owner) and self.stationed(nxt, exclude=d.id):
                alt = self.free_near(nxt, d.owner, exclude=d.id)
                if alt is not None and alt != nxt:
                    self.set_path(d, alt, allow_sea=False)

    def _capture(self, p, tag, src=None):
        ct = self.ctag(p)
        if ct == tag or not self.at_war(tag, ct):
            return
        ot = self.otag(p)
        lead = self.helpers.get((self.boss(tag), self.boss(ct))) if self.__dict__.get("_helpers") else None
        if lead and self.countries[lead].alive and self.at_war(lead, ct):
            tag = lead
        new = ot if (ot != ct and self.countries[ot].alive and self.allied(ot, tag)) else tag
        self.controller[p] = self.countries[new].idx
        self.dirty.add(p)
        if src is not None:
            self.captures.append((p, src))

    def _combat(self):
        groups = defaultdict(list)
        for i in list(self.active):
            d = self.divisions.get(i)
            if d and d.attacking is not None:
                groups[d.attacking].append(d)
        for prov, atts in groups.items():
            defenders = [self.divisions[i] for i in self.prov_units.get(prov, ())
                         if self.at_war(atts[0].owner, self.divisions[i].owner)]
            if not defenders:
                for a in atts:
                    a.attacking = None
                continue
            self._fight(atts, max(defenders, key=lambda x: x.org + x.hp), prov)

    def _fight(self, atts, D, prov):
        rng = self.rng
        dc = self.countries[D.owner]
        ds = dc.stats(D.utype)
        self.fought.add(D.id)
        d_org = max(0.1, D.org / ds["org"])
        _, t_def, t_att, _ = TERRAIN[self.world.terrain[prov]]
        dg = generals.get(self, D)
        d_def = 1.25 * self.sc.get("def_mult", 1.0) * ds["df"] * (1 + 0.12 * self.fort[prov]) * (0.5 + 0.5 * d_org) * (0.6 + 0.4 * D.hp / ds["hp"])
        d_def *= t_def * generals.def_mult(dg) * self._dmult(D.owner, atts[0].owner) * vet_mult(D.xp)
        D.xp += 1
        if dg:
            generals.gain_xp(self, dg)
        att_gens = set()
        hits = 0.0
        for a in atts:
            s = self.countries[a.owner].stats(a.utype)
            self.fought.add(a.id)
            ag = generals.get(self, a)
            h = (s["sa"] * (1 - ds["hard"]) + s["ha"] * ds["hard"]) * (0.5 + 0.5 * max(0.1, a.org / s["org"]))
            h *= generals.att_mult(ag, a.utype) * self._dmult(a.owner, D.owner) * vet_mult(a.xp)
            a.xp += 1
            if ag:
                att_gens.add(ag["id"])
            if not (ag and "mountain" in generals.traits(ag)):
                h *= t_att * (0.75 if t_att < 1 and s["hard"] >= 0.5 else 1.0)
            h *= math.sqrt(max(0.05, a.hp / s["hp"])) * rng.uniform(0.85, 1.15)
            if s["pierce"] < ds["armor"]:
                h *= 0.6
            if a.prov >= self.world.n_land:
                h *= 0.5
            hits += h
        for gid in att_gens:
            generals.gain_xp(self, self.generals[gid])
        e = absorb(hits, d_def) * 0.6
        D.org -= e
        D.hp -= e * 0.4
        for a in atts:
            s = self.countries[a.owner].stats(a.utype)
            ch = (ds["sa"] * (1 - s["hard"]) + ds["ha"] * s["hard"]) * 0.8 * (0.5 + 0.5 * d_org)
            ch *= self._dmult(D.owner, a.owner) * vet_mult(D.xp)
            ch *= rng.uniform(0.85, 1.15)
            if ds["pierce"] < s["armor"]:
                ch *= 0.6
            ea = absorb(ch, s["df"] * 0.5 * (0.5 + 0.5 * max(0.1, a.org / s["org"])))
            a.org -= ea
            a.hp -= ea * 0.35
            if a.hp <= 0:
                self._remove_div(a, "погибла в атаке")
            elif a.org <= 0:
                a.org = 0
                self._halt(a)
        if D.hp <= 0:
            self._remove_div(D, "уничтожена")
        elif D.org <= 0:
            self._retreat(D, prov, atts)

    def _retreat(self, D, prov, atts):
        W = self.world
        D.org = 0
        att_provs = {a.prov for a in atts}
        best, best_score = None, -1e9
        for r, _ in W.nbrs[prov]:
            if r >= W.n_land or not self.allied(D.owner, self.ctag(r)) or self.enemy_in(r, D.owner)                     or self.stationed(r):
                continue
            score = -len(self.prov_units.get(r, ())) - 3 * sum(1 for x, _ in W.nbrs[r] if x in att_provs)
            if score > best_score:
                best, best_score = r, score
        if best is None:
            self._remove_div(D, "окружена и уничтожена")
            return
        self._relocate(D, best)
        D.path = []
        D.attacking = None
        self.active.discard(D.id)

    def naval_base(self, c):
        own = np.nonzero((self.owner == c.idx) & (self.controller == c.idx) & self.world.coastal[:self.world.n_land])[0]
        if len(own) == 0:
            return None
        p = int(own[np.argmax(self.dock[own] * 100 + self.vp[own])])
        return self.world.sea_nbrs[p][0]

    def spawn_ship(self, c, stype, quiet=False):
        zone = self.naval_base(c)
        if zone is None:
            return False
        ship = Ship(stype, c.sstats(stype)["hp"])
        fleet = next((f for f in self.fleets.values() if f.owner == c.tag and f.zone == zone and not f.path), None)
        if fleet is None:
            fleet = Fleet(self.next_id, c.tag, zone, [])
            self.next_id += 1
            self.fleets[fleet.id] = fleet
        fleet.ships.append(ship)
        if not quiet and self.human(c.tag):
            self.notify(c.tag, f"Спущен на воду: {NAVAL[stype]['name'].lower()}", (150, 200, 240))
        return True

    def _maybe_escape(self, f, here):
        c = self.countries[f.owner]
        hp = sum(s.hp for s in f.ships) / max(1, sum(c.sstats(s.stype)["hp"] for s in f.ships))
        if hp >= 0.45 or not any(self.at_war(f.owner, g.owner) for g in here if g.ships):
            return
        W = self.world
        home = self.naval_base(c)
        foes = {g.zone for g in self.fleets.values() if self.at_war(f.owner, g.owner)}
        opts = [z for z, _ in W.nbrs[f.zone] if z >= W.n_land and z not in foes]
        if not opts:
            return
        z = min(opts, key=lambda z: W.km(z, home) if home is not None else 0)
        f.zone, f.path, f.progress = z, [], 0.0
        if home is not None and home != z:
            self.order_fleet(f.id, home)
        self.notify(f.owner, f"Флот ({c.name}) вышел из боя и отступает в порт", (160, 200, 240))

    def fleet_power(self, f):
        c = self.countries[f.owner]
        return sum(c.sstats(s.stype)["atk"] * (0.4 + 0.6 * s.hp / c.sstats(s.stype)["hp"]) for s in f.ships)

    def order_fleet(self, fid, zone):
        f = self.fleets.get(fid)
        W = self.world
        if not f or zone < W.n_land:
            return False
        if zone == f.zone:
            f.path = []
            return True
        path = W.path(f.zone, zone, lambda p: p >= W.n_land, sea_cost=1.0)
        if not path:
            return False
        f.path = path
        f.progress = 0.0
        f.leg = W.km(f.zone, path[0])
        return True

    def _naval_hour(self):
        W = self.world
        zones = defaultdict(list)
        for f in list(self.fleets.values()):
            if f.path:
                f.progress += min(NAVAL[s.stype]["speed"] for s in f.ships)
                if f.progress >= f.leg:
                    f.zone = f.path.pop(0)
                    f.progress = 0.0
                    if f.path:
                        f.leg = W.km(f.zone, f.path[0])
            zones[f.zone].append(f)
        for zone, fl in zones.items():
            owners = {f.owner for f in fl}
            if len(owners) < 2:
                continue
            bases = {f.owner: self.naval_base(self.countries[f.owner]) for f in fl}
            for f in fl:
                foes = [g for g in fl if self.at_war(f.owner, g.owner) and g.ships]
                if not foes or not f.ships:
                    continue
                dmg = self.fleet_power(f) * 0.015 * self.rng.uniform(0.8, 1.2)
                for _ in range(3):
                    g = self.rng.choice(foes)
                    if g.ships:
                        cover = 0.35 if bases.get(g.owner) == zone else 1.0
                        self.rng.choice(g.ships).hp -= dmg / 3 * cover
            for f in fl:
                sunk = [s for s in f.ships if s.hp <= 0]
                for s in sunk:
                    f.ships.remove(s)
                    self.notify(f.owner, f"Потоплен {NAVAL[s.stype]['name'].lower()} ({self.countries[f.owner].name})",
                                (240, 120, 100) if f.owner == self.player else (160, 200, 240))
                if not f.ships:
                    self.fleets.pop(f.id, None)
                else:
                    self._maybe_escape(f, fl)
        for i in list(self.active):
            d = self.divisions.get(i)
            if d is None or d.prov < W.n_land:
                continue
            here = zones.get(d.prov, ())
            if any(self.at_war(d.owner, f.owner) for f in here) and not any(
                    self.allied(d.owner, f.owner) for f in here):
                d.hp -= 4
                if d.hp <= 0:
                    self._remove_div(d, "потоплена при переправе")

    def side(self, tag):
        f = self.countries[self.boss(tag)].faction
        return (set(self.factions[f]["members"]) | self.bloc(tag)) if f else self.bloc(tag)

    def power(self, t):
        return sum(len(self.by_owner.get(x, ())) for x in self.bloc(t)) + 1

    def _cooldown(self, a, b, kind, days=30):
        cd = self.__dict__.setdefault("req_cd", {})
        key = (a, b, kind)
        if key in cd and (self.date - cd[key]).days < days:
            return (self.date - cd[key]).days - days
        cd[key] = self.date
        return 0

    def propose_alliance(self, a, b):
        ca, cb = self.countries[a], self.countries[b]
        if self.allied(a, b) or self.at_war(a, b) or ca.overlord or cb.overlord:
            return False, "Альянс невозможен"
        if any(self.at_war(b, x) for x in self.side(a)) or any(self.at_war(a, x) for x in self.side(b)):
            return False, f"{cb.name}: вы воюете с нашими друзьями"
        if self.human(b):
            return self._offer(a, b, "ally")
        wait = self._cooldown(a, b, "ally")
        if wait:
            return False, f"Можно снова спросить через {-wait} дн."
        common = bool(self.enemies[a] & self.enemies[b])
        rival = ca.faction and cb.faction and ca.faction != cb.faction
        chance = 0.3 + 0.35 * common + 0.3 * min(1.0, self.power(a) / self.power(b)) - 0.4 * bool(rival)
        if self.rng.random() < chance:
            self._ally(a, b)
            return True, f"{cb.name}: да! Альянс заключён"
        return False, f"{cb.name}: нет, альянс не нужен"

    def _ally(self, a, b):
        ca, cb = self.countries[a], self.countries[b]
        self.alliances = set(self.alliances) | {frozenset((a, b))}
        self._diplo_changed()
        self.messages.append((self.date, f"Альянс заключён: {ca.name} и {cb.name}", (150, 220, 150)))
        self.notify(a, f"Альянс заключён: {cb.name}", (150, 220, 150))
        self.notify(b, f"Альянс заключён: {ca.name}", (150, 220, 150))

    def break_alliance(self, a, b):
        pair = frozenset((self.boss(a), self.boss(b)))
        if pair in self.alliances:
            self.alliances = set(self.alliances) - {pair}
            self._diplo_changed()
            self.messages.append((self.date, f"Альянс разорван: {self.countries[a].name} и {self.countries[b].name}",
                                  (220, 160, 120)))
            self._fix_access((a, b))

    def border_provinces(self, a, b):
        W, n = self.world, self.world.n_land
        ia, ib = self.countries[a].idx, self.countries[b].idx
        mine = np.nonzero((self.owner == ib) & (self.controller == ib))[0]
        cap = self.countries[b].capital
        return [int(p) for p in mine if p != cap and any(q < n and self.controller[q] == ia for q, _ in W.nbrs[p])]

    def can_give(self, b, p):
        cb = self.countries[b]
        return 0 <= p < self.world.n_land and self.owner[p] == cb.idx and self.controller[p] == cb.idx             and p != cb.capital

    def prov_chance(self, a, b, provs):
        if not provs:
            return 0.0
        ratio = self.power(a) / self.power(b)
        border = set(self.border_provinces(a, b))
        cost = sum((1 + 0.3 * int(self.vp[p])) * (1 if p in border else 1.5) for p in provs)
        friend = 0.15 if self.allied(a, b) else 0.03
        base = max(0.0, min(0.85, (ratio - 1.5) * 0.3))
        return min(0.95, base * max(0.0, 1 - 0.04 * cost) + friend)

    REQ_NAMES = {"money": "$", "mp": "тыс. людей", "civ": "фабрик", "div": "дивизий", "prov": "провинций"}

    def request(self, a, b, kind, amount, provs=None):
        cb = self.countries[b]
        err, provs = self._req_check(a, b, kind, amount, provs)
        if err:
            return False, err
        if self.human(b):
            return self._offer(a, b, "req", req=kind, amount=amount, provs=provs)
        ratio = self.power(a) / self.power(b)
        friend = 0.4 if self.allied(a, b) else 0.1 if not self.enemies[b] else 0.0
        if kind == "prov":
            chance = self.prov_chance(a, b, provs)
        elif kind == "mp":
            chance = 0.25 + friend * 1.5 + max(0.0, min(0.4, (ratio - 1) * 0.2))
        elif kind == "money":
            common = 0.2 if self.enemies[a] & self.enemies[b] else 0.0
            chance = 0.25 + friend * 1.5 + common + max(0.0, min(0.3, (ratio - 1) * 0.15))
        elif kind == "div":
            chance = 0.08 + friend + max(0.0, min(0.3, (ratio - 1.5) * 0.15))
        else:
            chance = 0.12 + friend + max(0.0, min(0.35, (ratio - 1.5) * 0.15))
        wait = self._cooldown(a, b, kind)
        if wait:
            return False, f"Можно снова спросить через {-wait} дн."
        if self.rng.random() >= chance:
            return False, f"{cb.name}: отказ"
        return True, self._grant(a, b, kind, amount, provs)

    def _req_check(self, a, b, kind, amount, provs):
        cb = self.countries[b]
        if a == b or self.at_war(a, b) or cb.overlord or not cb.alive:
            return "Сейчас просить нельзя", provs
        if kind == "prov":
            provs = [p for p in provs if self.can_give(b, p)] if provs is not None \
                else self.border_provinces(a, b)[:amount]
            return ("Не выбрано ни одной провинции" if not provs else None), provs
        if amount <= 0:
            return "Укажите, сколько просить", provs
        k = 1 if self.human(b) else 2 if kind == "money" else 3
        have = {"mp": cb.manpower, "money": cb.money, "civ": cb.civ, "div": len(self._spare_divs(b))}[kind]
        if have < amount * k:
            return f"У {cb.name} столько нет ({self.REQ_NAMES[kind]}: {int(have)})", provs
        return None, provs

    def _spare_divs(self, tag):
        n = self.world.n_land
        return [d for d in self.by_owner.get(tag, ()) if d.id in self.divisions and d.prov < n and d.attacking is None]

    def _grant(self, a, b, kind, amount, provs=None):
        ca, cb = self.countries[a], self.countries[b]
        if kind == "prov":
            for p in provs:
                self.owner[p] = self.controller[p] = ca.idx
            self.dirty.update(provs)
            self._fix_access((b,))
            self._recount()
            text = f"{cb.name} передаёт нам провинций: {len(provs)}"
        elif kind == "mp":
            amount = min(amount, cb.manpower)
            cb.manpower -= amount
            ca.manpower += amount
            text = f"{cb.name} присылает {amount} тыс. добровольцев"
        elif kind == "money":
            amount = min(amount, max(0, int(cb.money)))
            cb.money -= amount
            ca.money += amount
            text = f"{cb.name} даёт нам {amount} $"
        elif kind == "div":
            moved = self._spare_divs(b)[:amount]
            for d in moved:
                d.owner, d.general, d.path = a, None, []
            self._recount()
            self._fix_access((a,))
            text = f"{cb.name} передаёт нам дивизий: {len(moved)}"
        else:
            left = amount
            for p in np.nonzero((self.owner == cb.idx) & (self.civ > 0))[0]:
                k = min(left, int(self.civ[p]))
                self.civ[p] -= k
                self.civ[ca.capital] += k
                left -= k
                if not left:
                    break
            self._recount()
            text = f"{cb.name} отдаёт нам фабрик: {amount - left}"
        self.notify(a, text, (150, 220, 150))
        return text

    def gift(self, a, b, kind, amount):
        ca, cb = self.countries[a], self.countries[b]
        if a == b or self.at_war(a, b) or amount <= 0:
            return False, "Сейчас подарить нельзя"
        have = {"mp": ca.manpower, "money": ca.money, "div": len(self._spare_divs(a))}.get(kind, 0)
        if have < amount:
            return False, f"Столько у нас нет ({self.REQ_NAMES[kind]}: {int(have)})"
        self._grant(b, a, kind, amount)
        return True, f"Подарено: {amount} {self.REQ_NAMES[kind]} — {cb.name}"


    def _offer(self, a, b, kind, **data):
        offers = self.__dict__.get("offers", [])
        if any(o["from"] == a and o["to"] == b and o["kind"] == kind for o in offers):
            return False, f"{self.countries[b].name} ещё не ответил на прошлое предложение"
        self.offer_seq = self.__dict__.get("offer_seq", 0) + 1
        o = {"id": self.offer_seq, "from": a, "to": b, "kind": kind, **data}
        self.__dict__.setdefault("offers", []).append(o)
        self.notify(b, f"{self.countries[a].name} {self.offer_text(o)} — ответьте вверху экрана", (255, 204, 64))
        return True, f"Отправлено: {self.countries[b].name} ответит сам"

    def offer_text(self, o):
        k = o["kind"]
        if k == "req":
            n = len(o["provs"]) if o["req"] == "prov" else o["amount"]
            return f"просит: {n} {self.REQ_NAMES[o['req']]}"
        if k == "ally":
            return "предлагает альянс"
        if k == "peace":
            return "предлагает мир"
        if k == "help":
            return f"зовёт в войну против {self.countries[o['enemy']].name}"
        return f"предлагает купить {o['n']} × {LAND[o['utype']]['name'].lower()} за {o['pay']} $"

    def answer_offer(self, tag, oid, yes):
        offers = self.__dict__.get("offers", [])
        o = next((x for x in offers if x["id"] == oid and x["to"] == tag), None)
        if o is None:
            return False, "Предложение уже неактуально"
        offers.remove(o)
        a, b, k = o["from"], o["to"], o["kind"]
        ca, cb = self.countries[a], self.countries[b]
        if not yes:
            self.notify(a, f"{cb.name} отказывает: {self.offer_text(o)}", (220, 160, 120))
            return True, "Вы отказали"
        if k == "req":
            err, provs = self._req_check(a, b, o["req"], o["amount"], o["provs"])
            if err:
                return False, err
            self._grant(a, b, o["req"], o["amount"], provs)
            return True, f"Вы отдали: {ca.name}"
        if k == "ally":
            if self.allied(a, b) or self.at_war(a, b):
                return False, "Альянс уже невозможен"
            self._ally(a, b)
            return True, f"Альянс с {ca.name}"
        if k == "peace":
            if not self.at_war(a, b):
                return False, "Войны уже нет"
            self.make_peace(a, b)
            self.notify(a, f"{cb.name} соглашается на мир", (150, 220, 150))
            return True, f"Мир с {ca.name}"
        if k == "help":
            ok = self.help_ally(b, o["enemy"], a)
            if ok:
                self.notify(a, f"{cb.name} вступает в войну на нашей стороне", (150, 220, 150))
            return ok, "Мы вступили в войну" if ok else "Помочь уже нельзя"
        if cb.money < o["pay"] or self.at_war(a, b):
            return False, f"Не хватает денег: нужно {o['pay']} $"
        for _ in range(o["n"]):
            ca.production.append({"utype": o["utype"], "progress": 0.0, "buyer": b})
        self.notify(a, f"{cb.name} покупает оружие: заказ в очереди заводов", (150, 220, 150))
        return True, "Заказ принят — оплата при поставке"

    def sell_arms(self, a, b, utype, n):
        from country import unit_price
        ca, cb = self.countries[a], self.countries[b]
        if self.at_war(a, b) or not ca.has_unit(utype):
            return False, "Им сейчас не продать"
        if ca.mil == 0:
            return False, "Нет военных заводов"
        pay = 2 * unit_price(utype) * n
        if cb.money < pay:
            return False, f"У {cb.name} нет {pay} $"
        if self.human(b):
            return self._offer(a, b, "arms", utype=utype, n=n, pay=pay)
        wait = self._cooldown(a, b, "arms")
        if wait:
            return False, f"Новый заказ через {-wait} дн."
        want = 0.45 + 0.35 * bool(self.enemies[b]) + 0.15 * self.allied(a, b) + 0.1 * (cb.money > pay * 4)
        if self.rng.random() >= want:
            return False, f"{cb.name}: оружие пока не нужно"
        for _ in range(n):
            ca.production.append({"utype": utype, "progress": 0.0, "buyer": b})
        return True, f"{cb.name} заказывает {n} × {LAND[utype]['name'].lower()} — {pay} $ при поставке"

    def strike_reach(self, c, p):
        n = self.world.n_land
        return any(q < n and self.controller[q] == c.idx for q, _ in self.world.nbrs[p])

    def missile_range(self, c):
        return self.world.w * 0.05 * (1 + c.bonus.get("missile", 0) * 0.5)

    def silo_ready(self, c, b):
        fired = self.__dict__.setdefault("silo_fired", {})
        return (0 <= b < self.world.n_land and self.silo[b] > 0 and self.owner[b] == c.idx
                and self.controller[b] == c.idx and fired.get(b) != self.date.date())

    def silos(self, c):
        return [int(b) for b in np.nonzero(self.silo)[0] if self.silo_ready(c, b)]

    def in_range(self, c, b, p):
        W = self.world
        return math.hypot(W.cx[p] - W.cx[b], W.cy[p] - W.cy[b]) <= self.missile_range(c)

    def strike(self, tag, kind, p, base=None):
        c, s, n = self.countries[tag], STRIKE[kind], self.world.n_land
        if not c.has_unit(kind):
            return False, "Сначала изучите технологию"
        if not (0 <= p < n) or not self.at_war(tag, self.ctag(p)):
            return False, "Цель — провинция врага, с которым идёт война"
        if kind == "fpv" and not self.strike_reach(c, p):
            return False, "Дроны долетают только до провинций у линии фронта"
        if kind == "missile":
            bases = [base] if base is not None else self.silos(c)
            bases = [b for b in bases if self.silo_ready(c, b)]
            if not bases:
                return False, "Нет готовой ракетной базы (стреляет раз в день)"
            bases = [b for b in bases if self.in_range(c, b, p)]
            if not bases:
                return False, "Цель слишком далеко от ракетной базы"
        day, used = c.__dict__.get("fpv_day", (None, 0))
        if kind == "fpv" and day == self.date.date() and used >= 3:
            return False, "Дроны на сегодня кончились (3 вылета в день)"
        if c.money < s["price"]:
            return False, f"Нужно {s['price']} $"
        c.money -= s["price"]
        if kind == "fpv":
            c.fpv_day = (self.date.date(), used + 1 if day == self.date.date() else 1)
        if kind == "missile":
            self.silo_fired[bases[0]] = self.date.date()
        mult = 1 + c.bonus.get(s["bonus"], 0)
        hit = 0
        for i in list(self.prov_units.get(p, ())):
            d = self.divisions[i]
            if not self.at_war(tag, d.owner):
                continue
            k = mult * (max(0.2, 1 - self.countries[d.owner].bonus.get("ew", 0)) if kind == "fpv" else 1)
            d.hp -= s["dmg"] * k
            d.org = max(0.0, d.org - s["org"] * k)
            hit += 1
            if d.hp <= 0:
                self._remove_div(d, "уничтожена ударом с воздуха")
        where = self.world.cities.get(p, {}).get("name") or self.countries[self.otag(p)].name
        text = f"{s['name']}: {where} — задето дивизий: {hit}"
        if not hit and kind == "missile" and self.at_war(tag, self.otag(p)):
            for arr, what in ((self.mil, "военный завод"), (self.civ, "фабрика"), (self.dock, "верфь"),
                              (self.fort, "укрепления")):
                if arr[p] > 0:
                    arr[p] -= 1
                    self._recount()
                    text = f"{s['name']}: {where} — разрушено: {what}"
                    break
        self.strikes.append((p, kind))
        victim = self.ctag(p)
        for t in {tag, victim}:
            if self.human(t):
                self.notify(t, text if t == tag else f"По нам ударили! {text}",
                            (255, 200, 120) if t == tag else (255, 110, 90))
        return True, text

    def deliver_arms(self, seller, item):
        from country import unit_price
        cb = self.countries.get(item["buyer"])
        if cb is None or not cb.alive or self.at_war(seller.tag, cb.tag):
            self.notify(seller.tag, f"Заказ оружия отменён: {cb.name if cb else item['buyer']}", (220, 160, 120))
            return True
        pay, cost, mp = 2 * unit_price(item["utype"]), unit_price(item["utype"]), LAND[item["utype"]]["mp"]
        if cb.money < pay or cb.manpower < mp or seller.money < cost:
            return False
        if not self.spawn_division(cb, item["utype"]):
            return False
        cb.money -= pay
        cb.manpower -= mp
        seller.money += pay - cost
        self.notify(seller.tag, f"Оружие доставлено: {cb.name} платит {pay} $ (прибыль {pay - cost} $)", (150, 220, 150))
        return True

    def _ally_gifts(self):
        me = self.countries.get(self.player)
        if not me or not me.alive:
            return
        for t in sorted(self.partners(me.tag) | (self.side(me.tag) - {me.tag})):
            c = self.countries[t]
            if c.alive and c.tag != me.tag and not c.overlord and c.money > 1500 and                     self.rng.random() < (0.3 if self.enemies[me.tag] else 0.1):
                amount = int(min(c.money * 0.1, 400)) // 10 * 10
                c.money -= amount
                me.money += amount
                self.add_news("Помощь союзника", f"{c.name} присылает нам {amount} $. "
                              "Друзья помогают друг другу!", t)
                return

    def gift_manpower(self, a, b, amount):
        ca, cb = self.countries[a], self.countries[b]
        if ca.manpower < amount:
            return False, "Не хватает людей"
        ca.manpower -= amount
        cb.manpower += amount
        return True, f"Отправлено {amount} тыс. человек: {cb.name}"

    def partners(self, t):
        b = self.boss(t)
        return {x for pair in self.alliances if b in pair for x in pair if x != b and self.countries[x].alive}

    def declare_war(self, a, b, quiet=False, with_allies=True, call_chance=1.0, att_chance=None):
        if a == b or self.allied(a, b) or self.at_war(a, b) or self.countries[a].overlord:
            return False
        refused, ask, joined = [], set(), []

        def gather(t, defending):
            nonlocal ask
            side = {x for x in self.bloc(t) if self.countries[x].alive}
            if not with_allies:
                return side
            pals = self.partners(t) if defending else set()
            for x in sorted((self.side(t) | pals) - side):
                cx = self.countries[x]
                if not cx.alive or cx.overlord or x in side:
                    continue
                if self.human(x):
                    if defending and self.boss(t) != x:
                        ask.add(x)
                    continue
                chance = max(call_chance, 0.8) if x in pals else call_chance
                if not defending and att_chance is not None:
                    chance = att_chance
                if chance <= 0:
                    continue
                if chance >= 1.0 or self.rng.random() < chance:
                    side |= self.bloc(x)
                    if defending and not self.at_war(x, a):
                        joined.append(x)
                else:
                    refused.append(cx.name)
            return side

        sa = gather(a, False)
        sb = gather(b, True)
        if sa & sb:
            return False
        if self.player and self.boss(b) == self.boss(self.player):
            for x in joined:
                self.helpers.setdefault((x, self.boss(a)), self.boss(b))
        self.__dict__.setdefault("war_since", {})[frozenset((self.boss(a), self.boss(b)))] = self.date
        for x in sa:
            for y in sb:
                self.enemies[x].add(y)
                self.enemies[y].add(x)
        self._diplo_changed()
        if not quiet:
            self.messages.append((self.date, f"{self.countries[a].name} объявляет войну: {self.countries[b].name}",
                                  (240, 110, 90)))
            if self._newsworthy(a, b):
                self.add_news("Война!", f"{self.countries[a].name} объявляет войну стране {self.countries[b].name}. "
                              f"Против {self.countries[b].name} выступают стран: {len(sa)}, на её стороне: {len(sb)}.",
                              a)
            if refused:
                self.messages.append((self.date, "Отказались вступать в войну: " + ", ".join(refused[:6])
                                      + (" и др." if len(refused) > 6 else ""), (220, 190, 120)))
        for x in ask - {self.player}:
            if self.countries[x].alive and not self.at_war(x, a) and not self.allied(x, a):
                self._offer(b, x, "help", enemy=a)
        if self.player in ask and self.countries[self.player].alive and not self.at_war(self.player, a) \
                and not self.allied(self.player, a):
            ca, cb = self.countries[a], self.countries[b]
            self.add_news("Союзник просит помощи!",
                          f"{ca.name} напала на нашего союзника — {cb.name}. Их правительство просит нас вступить "
                          f"в войну. Если поможем, захваченные нами земли {ca.name} достанутся союзнику.\n\n"
                          "Как поступить?", b,
                          options=[(f"Помочь: война с {ca.name}", ("help", self.player, a, b)),
                                   ("Остаться в стороне", None)])
        return True

    @property
    def helpers(self):
        return self.__dict__.setdefault("_helpers", {})

    def help_ally(self, me, enemy, ally):
        if not self.countries[ally].alive or not self.at_war(ally, enemy):
            return False
        if self.declare_war(me, enemy, with_allies=False):
            self.helpers.setdefault((me, self.boss(enemy)), self.boss(ally))
            self.notify(me, f"Мы вступили в войну на стороне: {self.countries[ally].name}", (255, 200, 90))
            return True
        return False

    def call_allies(self, a, enemy):
        if not self.at_war(a, enemy):
            return False, "Сначала нужна война"
        pals = self.partners(a)
        cands = [x for x in sorted((self.side(a) | pals) - self.bloc(a))
                 if self.countries[x].alive and not self.countries[x].overlord and not self.at_war(x, enemy)
                 and not self.allied(x, enemy)]
        if not cands:
            return False, "Звать некого: нет союзников, которые ещё не воюют"
        wait = self._cooldown(a, self.boss(enemy), "call")
        if wait:
            return False, f"Союзники ответят снова через {-wait} дн."
        joined, refused = [], []
        ratio = self.power(a) / max(1, self.power(enemy))
        for x in cands:
            cx = self.countries[x]
            if self.human(x) and x != self.player:
                self._offer(a, x, "help", enemy=enemy)
                continue
            if x == self.player:
                if not any(n["options"] and n["tag"] == a for n in self.news):
                    self.add_news("Союзник просит помощи!", f"{self.countries[a].name} зовёт нас в войну против "
                                  f"{self.countries[enemy].name}. Захваченные нами земли достанутся союзнику.\n\n"
                                  "Как поступить?", a, options=[(f"Помочь: война с {self.countries[enemy].name}",
                                                                 ("help", x, enemy, a)), ("Остаться в стороне", None)])
                continue
            chance = (0.75 if x in pals else 0.55) + 0.2 * bool(self.enemies[x] & self.enemies[a]) \
                + min(0.15, (ratio - 1) * 0.1) - 0.3 * bool(self.enemies[x])
            if self.rng.random() < chance and self.declare_war(x, enemy, quiet=True, with_allies=False):
                self.helpers.setdefault((x, self.boss(enemy)), self.boss(a))
                joined.append(cx.name)
            else:
                refused.append(cx.name)
        text = ("Вступили в войну: " + ", ".join(joined[:5]) if joined else "Никто не пришёл")
        text += (". Отказались: " + ", ".join(refused[:4]) if refused else "")
        self.messages.append((self.date, text, (150, 220, 150) if joined else (220, 160, 120)))
        if joined and self._newsworthy(a):
            self.add_news("Союзники выступили!", f"На зов {self.countries[a].name} откликнулись: "
                          f"{', '.join(joined)}. Земли, которые они займут, перейдут {self.countries[a].name}.", a)
        return bool(joined), text

    def make_peace(self, a, b):
        for x in self.bloc(a):
            for y in self.bloc(b):
                if self.at_war(x, y):
                    self._peace_pair(x, y)
        self.messages.append((self.date, f"Мир: {self.countries[a].name} и {self.countries[b].name}", (150, 220, 150)))
        if self._newsworthy(a, b):
            self.add_news("Мирный договор", f"{self.countries[a].name} и {self.countries[b].name} подписали мир. "
                          "Захваченные земли остаются у тех, кто их взял.", a)

    def _peace_pair(self, a, b):
        self._diplo_changed()
        if self.__dict__.get("_helpers"):
            self.helpers.pop((a, b), None)
            self.helpers.pop((b, a), None)
        self.enemies[a].discard(b)
        self.enemies[b].discard(a)
        ia, ib = self.countries[a].idx, self.countries[b].idx
        m = ((self.owner == ia) & (self.controller == ib)) | ((self.owner == ib) & (self.controller == ia))
        self.owner[m] = self.controller[m]
        for c in (self.countries[a], self.countries[b]):
            own = np.nonzero(self.owner == c.idx)[0]
            if len(own) and self.owner[c.capital] != c.idx:
                c.capital = int(own[np.argmax(self.vp[own])])
        self.dirty.update(np.nonzero(m)[0].tolist())
        self._recount()
        self._fix_access((a, b))

    def _fix_access(self, tags):
        for t in tags:
            for d in list(self.divisions.values()):
                if d.owner == t:
                    if d.path and not all(self.can_enter(t, p) for p in d.path):
                        self._halt(d)
                        if d.id not in self.divisions:
                            continue
                    if d.prov < self.world.n_land and not self.can_enter(t, d.prov):
                        self._evict(d)

    def _evict(self, d):
        c = self.countries[d.owner]
        start = c.capital if self.controller[c.capital] == c.idx else None
        p = self.free_near(start, d.owner, exclude=d.id) if start is not None else None
        if p is None:
            self._remove_div(d, "расформирована")
        else:
            self._relocate(d, p)
            d.path = []

    def war_score(self, tag):
        c = self.countries[tag]
        own = (self.owner == c.idx) & self.core
        if not own.any():
            own = self.owner == c.idx
        tot = self.vp[own].sum()
        return float(self.vp[own & (self.controller == c.idx)].sum()) / max(1, tot)

    def offer_peace(self, a, b):
        if not self.at_war(a, b) or self.countries[a].overlord:
            return False
        b = self.boss(b)
        if self.human(b):
            return self._offer(a, b, "peace")[0]
        sa, sb = self.war_score(a), self.war_score(b)
        if sb < sa - 0.08 or self.rng.random() < 0.12:
            self.make_peace(a, b)
            return True
        self.messages.append((self.date, f"{self.countries[b].name} отвергает мир", (220, 160, 120)))
        return False

    def join_faction(self, tag, name):
        c = self.countries[tag]
        f = self.factions.get(name)
        if not f or c.overlord or c.faction == name or any(self.at_war(tag, m) for m in f["members"]):
            return False
        self._diplo_changed()
        for t in self.bloc(tag):
            ct = self.countries[t]
            if ct.faction:
                self.factions[ct.faction]["members"].discard(t)
            f["members"].add(t)
            ct.faction = name
        for m in list(f["members"]):
            for e in list(self.enemies.get(m, ())):
                if e != tag and not self.allied(tag, e):
                    self.declare_war(tag, e, quiet=True, with_allies=False)
        self.messages.append((self.date, f"{c.name} вступает во фракцию «{name}»", (200, 200, 240)))
        if self._newsworthy(tag):
            self.add_news("Новый союзник", f"{c.name} вступает во фракцию «{name}». Враги фракции — теперь и её враги.",
                          tag)
        return True

    def leave_faction(self, tag):
        c = self.countries[tag]
        if c.faction and not c.overlord:
            self.messages.append((self.date, f"{c.name} выходит из фракции «{c.faction}»", (200, 200, 240)))
            name = c.faction
            self._diplo_changed()
            for t in self.bloc(tag):
                self.factions[name]["members"].discard(t)
                self.countries[t].faction = None

    def _capitulate(self, c):
        self._diplo_changed()
        own = np.nonzero(self.owner == c.idx)[0]
        enemy_idx = [self.countries[t].idx for t in self.enemies[c.tag] if self.countries[t].alive]
        held = self.controller[own]
        core_held = self.controller[own[self.core[own]]]
        occ = core_held[np.isin(core_held, enemy_idx)]
        if len(occ) == 0:
            occ = held[np.isin(held, enemy_idx)]
        if len(occ):
            victor = int(np.bincount(occ).argmax())
        elif enemy_idx:
            victor = max(enemy_idx, key=lambda i: len(self.by_owner.get(self.tags[i], ())))
        else:
            return
        new_owner = np.where(np.isin(held, enemy_idx), held, victor).astype(np.int16)
        self.owner[own] = new_owner
        self.controller[own] = new_owner
        occ_by_loser = np.nonzero((self.controller == c.idx) & (self.owner != c.idx))[0]
        self.controller[occ_by_loser] = self.owner[occ_by_loser]
        for d in list(self.divisions.values()):
            if d.owner == c.tag:
                self._remove_div(d)
        for f in [f for f in self.fleets.values() if f.owner == c.tag]:
            self.fleets.pop(f.id)
        for e in list(self.enemies[c.tag]):
            self.enemies[e].discard(c.tag)
        self.enemies[c.tag].clear()
        if self.__dict__.get("_helpers"):
            self._helpers = {k: v for k, v in self._helpers.items() if c.tag not in k and v != c.tag}
        if c.faction:
            self.factions[c.faction]["members"].discard(c.tag)
        for p in self.countries.values():
            if p.overlord == c.tag and p.alive:
                p.overlord = None
                self.dirty.update(np.nonzero(self.owner == p.idx)[0].tolist())
                old = set(self.factions[p.faction]["members"]) if p.faction else set()
                if p.faction:
                    self.factions[p.faction]["members"].discard(p.tag)
                    p.faction = None
                for e in list(self.enemies[p.tag]):
                    self._peace_pair(p.tag, e)
                self._fix_access(old | {p.tag})
                self.messages.append((self.date, f"{p.name} становится независимой", (200, 200, 240)))
        c.alive = False
        c.production.clear()
        c.construction.clear()
        c.shipyard.clear()
        self.dirty.update(own.tolist())
        self.dirty.update(occ_by_loser.tolist())
        self.messages.append((self.date, f"{c.name} капитулирует! Победитель: {self.countries[self.tags[victor]].name}",
                              (255, 200, 90)))
        if self._newsworthy(c.tag):
            self.add_news(f"{c.name} капитулирует!", f"Армия сложила оружие, правительство подписало капитуляцию. "
                          f"Земли страны переходят победителям, главный — {self.countries[self.tags[victor]].name}.",
                          c.tag)
        if c.tag == self.player:
            self.over = "defeat"

    def _events(self):
        day = (self.date - self.start_date).days
        while self.events and self.events[0][0] <= day:
            _, kind, a, b, text = self.events.pop(0)
            if a not in self.countries or not self.countries[a].alive or self.countries[a].overlord:
                continue
            if a == self.player:
                if kind == "join" or (b in self.countries and self.countries[b].alive):
                    self.add_news("Историческое решение", text + "\n\nКак поступить?", a,
                                  [("Да, как в истории", (kind, a, b, text)), ("Нет, у нас свой путь", None)])
                continue
            if kind == "join":
                if self.join_faction(a, b):
                    self.messages.append((self.date, text, (230, 200, 120)))
            elif b in self.countries and self.countries[b].alive:
                if self.declare_war(a, b, quiet=True, with_allies=(kind == "war")):
                    self.messages.append((self.date, text, (240, 110, 90)))
                    if self._newsworthy(a, b):
                        self.add_news("Война!", text, a)

    def step_hour(self):
        self.hour += 1
        for i in list(self.active):
            d = self.divisions.get(i)
            if d is not None:
                self._move(d)
        self._combat()
        self._naval_hour()
        ai.hourly(self)
        if self.hour % 6 == 0:
            self._run_plan()
        if self.hour % 24 == 0:
            self.daily()

    def daily(self):
        self.date += datetime.timedelta(days=1)
        self._recount()
        self._economy()
        for c in self.countries.values():
            if c.alive:
                c.daily(self)
        self._reinforce()
        self._events()
        n = len(self.tags)
        core_vp = self.vp * self.core
        own_vp = np.bincount(self.owner, weights=core_vp, minlength=n)
        held_vp = np.bincount(self.owner, weights=core_vp * (self.owner == self.controller), minlength=n)
        all_vp = np.bincount(self.owner, weights=self.vp, minlength=n)
        all_held = np.bincount(self.owner, weights=self.vp * (self.owner == self.controller), minlength=n)
        no_core = own_vp == 0
        own_vp[no_core], held_vp[no_core] = all_vp[no_core], all_held[no_core]
        for c in list(self.countries.values()):
            if c.alive and self.enemies[c.tag]:
                ratio = held_vp[c.idx] / max(1, own_vp[c.idx])
                if ratio < 0.3 or own_vp[c.idx] == 0:
                    self._capitulate(c)
                elif self.controller[c.capital] != c.idx and not self._move_capital(c):
                    self._capitulate(c)
        ai.daily(self)
        formables.daily(self)
        if self.date.day == 15:
            self._ally_gifts()
        if (self.date - self.start_date).days % 30 == 7:
            for c in self.countries.values():
                if c.alive and not self.human(c.tag):
                    generals.auto_assign(self, c)
        self.fought.clear()

    def add_country(self, name, color):
        k = 1
        while f"X{k:02d}" in self.countries:
            k += 1
        tag = f"X{k:02d}"
        c = Country(tag, len(self.tags), name, tuple(color), False)
        self.tags.append(tag)
        lim = self.sc["tech_year"] - self.sc["minor_lag"]
        c.techs = {t["id"] for t in TECHS.values() if t["year"] <= lim} | {"inf1", "art1", "dd1"}
        c.recompute_bonus()
        c.money = 300.0
        c.custom = True
        self.countries[tag] = c
        return tag

    def paint(self, provs, tag):
        c = self.countries[tag]
        provs = [p for p in provs if 0 <= p < self.world.n_land and self.owner[p] != c.idx]
        if provs:
            self.owner[provs] = self.controller[provs] = c.idx
            self.core[provs] = True
            self.dirty.update(provs)
        return len(provs)

    def peace_all(self):
        for t in list(self.enemies):
            self.enemies[t].clear()
        self._diplo_changed()

    def finalize_custom(self):
        W = self.world
        for d in list(self.divisions.values()):
            if d.prov < W.n_land and self.owner[d.prov] != self.countries[d.owner].idx:
                self._remove_div(d)
        for c in self.countries.values():
            own = np.nonzero(self.owner == c.idx)[0]
            if len(own) == 0:
                c.alive = False
                for d in [d for d in self.divisions.values() if d.owner == c.tag]:
                    self._remove_div(d)
                for f in [f for f in self.fleets.values() if f.owner == c.tag]:
                    self.fleets.pop(f.id)
                if c.faction:
                    self.factions[c.faction]["members"].discard(c.tag)
                continue
            c.alive = True
            if c.capital < 0 or self.owner[c.capital] != c.idx:
                c.capital = int(own[np.argmax(self.vp[own] * 1000 + W.area[own] / 1e6)])
            if getattr(c, "custom", False):
                c.manpower = 6.0 * len(own)
                c.mp_gain = 0.02 * len(own)
                c.money = max(c.money, 300.0 + 10 * len(own))
        dead = {t for t, c in self.countries.items() if not c.alive}
        for c in self.countries.values():
            if c.overlord in dead:
                c.overlord = None
        for t in self.countries:
            self.enemies[t] -= dead
            if t in dead:
                self.enemies[t].clear()
        self.alliances = {p for p in self.alliances if not (p & dead)}
        self._recount()
        for c in self.countries.values():
            if c.alive and getattr(c, "custom", False) and not self.by_owner.get(c.tag):
                n = int(np.clip(int((self.owner == c.idx).sum()) // 6, 2, 20))
                for p in self._deploy_spots(c, n):
                    self._new_division(c, "infantry", p)
        self._recount()
        for c in self.countries.values():
            if c.alive and self.by_owner.get(c.tag) and not generals.of_country(self, c.tag):
                generals._new(self, c, 1)
                generals.auto_assign(self, c)
        self._diplo_changed()
        self.dirty_all = True

    def _economy(self):
        n = len(self.tags)
        ctrl = self.controller
        occ = np.where(self.owner == ctrl, 1.0, 0.3)
        vp = np.bincount(ctrl, weights=self.vp * occ, minlength=n)
        city = np.bincount(ctrl, weights=self.city * (self.owner == ctrl), minlength=n)
        ships = defaultdict(int)
        for f in self.fleets.values():
            ships[f.owner] += len(f.ships)
        for c in self.countries.values():
            if not c.alive:
                continue
            gross = c.civ + 0.3 * vp[c.idx] + CITY_INCOME * city[c.idx]
            upkeep = UPKEEP_DIV * len(self.by_owner.get(c.tag, ())) + UPKEEP_SHIP * ships[c.tag]
            c.income = gross - upkeep
            c.money += c.income
            c.manpower += CITY_MP * city[c.idx]

    def _move_capital(self, c):
        if c.cap_moves >= MAX_CAP_MOVES:
            return False
        W = self.world
        cand = np.nonzero((self.owner == c.idx) & (self.controller == c.idx))[0]
        if len(cand) and self.core[cand].any():
            cand = cand[self.core[cand]]
        if len(cand) == 0:
            return False
        cand = cand[np.argsort(-self.vp[cand], kind="stable")[:200]]
        enemy = {self.countries[t].idx for t in self.enemies[c.tag]}

        def score(p):
            front = any(q < W.n_land and self.controller[q] in enemy for q, _ in W.nbrs[p])
            return self.vp[p] + 3 * self.city[p] - 20 * front

        new = max(cand.tolist(), key=score)
        old = c.capital
        self.vp[old] = max(1, self.vp[old] - 10)
        self.vp[new] += 10
        c.capital = new
        c.cap_moves += 1
        c.money = min(c.money, c.money * 0.5)
        c.manpower *= 0.7
        c.recompute_bonus()
        city = W.cities.get(new, {}).get("name", "глубокий тыл")
        left = MAX_CAP_MOVES - c.cap_moves
        self.messages.append((self.date, f"{c.name}: столица пала, правительство бежит в {city}", (255, 160, 80)))
        if self._newsworthy(c.tag):
            self.add_news("Столица пала!", f"{c.name} теряет столицу. Правительство бежит в {city}. "
                          f"Казна наполовину пуста, людей на 30% меньше, заводы работают на {15 * c.cap_moves}% хуже. "
                          + ("Следующая потеря столицы — капитуляция!" if left == 0 else
                             f"Бежать можно ещё раз: {left}."), c.tag)
        return True

    def _newsworthy(self, *tags):
        if not self.player:
            return False
        me = self.player
        return any(t == me or self.at_war(me, t) or self.allied(me, t) or self.countries[t].major for t in tags)

    def add_news(self, title, text, tag=None, options=None):
        if self.player:
            self.news.append({"title": title, "text": text, "tag": tag, "date": self.date, "options": options})
            plain = [n for n in self.news if not n["options"]]
            for n in plain[:-12]:
                self.news.remove(n)

    def answer_news(self, action, item=None):
        if not self.news or (item is not None and self.news[0] is not item):
            return
        self.news.pop(0)
        if not action:
            return
        kind, a, b, text = action
        if kind == "help":
            self.help_ally(a, b, text)
        elif kind == "peace":
            if self.at_war(a, b):
                self.make_peace(a, b)
        elif kind == "join":
            self.join_faction(a, b)
        elif b in self.countries and self.countries[b].alive:
            self.declare_war(a, b, with_allies=(kind == "war"))

    def _dmult(self, tag, vs):
        _, mp, ma = DIFFICULTY.get(self.difficulty, DIFFICULTY["normal"])
        if tag == self.player:
            return mp
        return ma if vs == self.player else 1.0

    def visible(self):
        if self.difficulty != "hardcore" or not self.player:
            return None
        if self._vis_hour == self.hour and self._vis is not None:
            return self._vis
        W = self.world
        side = self.friends()
        seen = np.zeros(W.n_prov, dtype=bool)
        seen[:W.n_land] = np.isin(self.controller, [self.countries[t].idx for t in side])
        for d in self.divisions.values():
            if d.owner in side:
                seen[d.prov] = True
        for f in self.fleets.values():
            if f.owner in side:
                seen[f.zone] = True
        vis = seen.copy()
        vis[W.adj_b[seen[W.adj_a]]] = True
        vis[W.adj_a[seen[W.adj_b]]] = True
        self._vis_hour, self._vis = self.hour, vis
        return vis

    def friends(self):
        if self.__dict__.get("_friends_hour") != self.hour:
            self._friends = {t for t, c in self.countries.items() if c.alive and self.allied(self.player, t)}
            self._friends.add(self.player)
            self._friends_hour = self.hour
        return self._friends

    def can_see(self, owner, prov):
        vis = self.visible()
        return vis is None or bool(vis[prov]) or self.allied(self.player, owner)

    def plan_toggle(self, p, tag=None):
        tag = tag or self.player
        if not (0 <= p < self.world.n_land) or self.allied(tag, self.ctag(p)):
            return False
        self.plan_of(tag)["targets"] ^= {p}
        return True

    def plan_add(self, provs, arrow=None, tag=None):
        tag = tag or self.player
        pl = self.plan_of(tag)
        added = 0
        for p in provs:
            if p not in pl["targets"] and self.plan_toggle(p, tag):
                added += 1
        if arrow:
            pl["arrows"].append([(float(x), float(y)) for x, y in arrow])
        return added

    def plan_control(self, tag, action):
        pl = self.plan_of(tag)
        if action == "start":
            pl["active"] = True
            self._run_plan_for(tag)
        elif action == "stop":
            pl["active"] = False
        elif action == "clear":
            pl.update(targets=set(), divs=set(), active=False, arrows=[])
        return pl["active"]

    def plan_zone(self, poly, tag=None):
        W, n = self.world, self.world.n_land
        x, y = W.cx[:n], W.cy[:n]
        inside = np.zeros(n, dtype=bool)
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
            cross = (y0 > y) != (y1 > y)
            inside ^= cross & (x < x0 + (y - y0) * (x1 - x0) / ((y1 - y0) or 1e-9))
        return self.plan_add(np.nonzero(inside)[0].tolist(), tag=tag)

    def disband_factions(self):
        for c in self.countries.values():
            c.faction = None
        self.factions = {}
        self.peace_all()
        for a, b in self.sc["wars"]:
            if a in self.countries and b in self.countries:
                self.declare_war(a, b, quiet=True, with_allies=False)
        self._diplo_changed()

    def plan_set_divs(self, ids, tag=None):
        tag = tag or self.player
        pl = self.plan_of(tag)
        pl["divs"] = {i for i in ids if i in self.divisions and self.divisions[i].owner == tag}
        return len(pl["divs"])

    def _run_plan(self):
        for tag in list(self.__dict__.get("plans", {})):
            if tag and self.human(tag) and self.countries[tag].alive:
                self._run_plan_for(tag)

    def _run_plan_for(self, me):
        pl = self.plan_of(me)
        if not pl["active"]:
            return
        W = self.world
        pl["targets"] = {p for p in pl["targets"] if not self.allied(me, self.ctag(p))}
        pl["divs"] = {i for i in pl["divs"] if i in self.divisions}
        if not pl["targets"]:
            pl["active"] = False
            self.notify(me, "План наступления выполнен!", (92, 222, 112))
            return
        if not pl["divs"]:
            pl["active"] = False
            self.notify(me, "План остановлен: в нём не осталось дивизий", (255, 92, 80))
            return
        hot = {p for p in pl["targets"] if self.at_war(me, self.ctag(p))}
        if not hot:
            return
        starts = {self.divisions[i].prov for i in pl["divs"] if self.divisions[i].prov < W.n_land}
        seen, q, found = set(starts), deque(starts), set()
        while q and len(found) < len(hot):
            p = q.popleft()
            if p in hot:
                found.add(p)
            for r, _ in W.nbrs[p]:
                if r < W.n_land and r not in seen and self.can_enter(me, r):
                    seen.add(r)
                    q.append(r)
        if not found:
            pl["active"] = False
            self.notify(me, "План остановлен: до целей не дойти по суше", (255, 92, 80))
            return
        hot = list(found)
        load = defaultdict(int)
        idle = []
        for i in pl["divs"]:
            d = self.divisions[i]
            if d.path:
                load[d.path[-1]] += 1
            elif d.attacking is None and d.prov < W.n_land:
                idle.append(d)
        for d in idle:
            x, y = W.lon[d.prov], W.lat[d.prov]
            goal = min(hot, key=lambda p: (W.lon[p] - x) ** 2 + (W.lat[p] - y) ** 2 + 25 * load[p])
            if self.set_path(d, goal, allow_sea=False):
                load[goal] += 1

    def _reinforce(self):
        W = self.world
        for d in self.divisions.values():
            if d.id in self.fought or d.prov >= W.n_land:
                continue
            c = self.countries[d.owner]
            s = c.stats(d.utype)
            d.org = min(s["org"], d.org + 10)
            if d.hp < s["hp"] and c.money >= 0 and self.allied(d.owner, self.ctag(d.prov)):
                need = min(s["hp"] - d.hp, 12)
                cost = need * LAND[d.utype]["mp"] / s["hp"]
                if c.manpower >= cost:
                    c.manpower -= cost
                    d.hp += need
        for f in self.fleets.values():
            c = self.countries[f.owner]
            if c.dock > 0 and not f.path and f.zone == self.naval_base(c):
                for s in f.ships:
                    s.hp = min(c.sstats(s.stype)["hp"], s.hp + c.sstats(s.stype)["hp"] * 0.08)

    def build_spot(self, c, kind, prov=None):
        W = self.world
        mine = (self.owner == c.idx) & (self.controller == c.idx)
        if kind == "silo" and not c.has_unit("missile"):
            return None
        if kind in ("fort", "city", "silo"):
            arr, mx = {"fort": (self.fort, FORT_MAX), "city": (self.city, CITY_MAX), "silo": (self.silo, 1)}[kind]
            queued = sum(1 for it in c.construction if it["kind"] == kind and it["prov"] == prov)
            if prov is not None and prov < W.n_land and mine[prov] and arr[prov] + queued < mx:
                return prov
            return None
        own = np.nonzero(mine)[0]
        if kind == "dock":
            own = own[W.coastal[own]]
        if len(own) == 0:
            return None
        load = self.civ[own] + self.mil[own] + self.dock[own]
        score = self.vp[own] * 2 - load * 3 + (own == c.capital) * 5
        return int(own[np.argmax(score)])

    def queue_build(self, c, kind, prov=None):
        p = self.build_spot(c, kind, prov)
        if p is None:
            return False
        price = BUILD[kind]["money"]
        if c.money < price:
            return False
        c.money -= price
        c.construction.append({"kind": kind, "prov": p, "progress": 0.0, "paid": price})
        return True

    def order(self, c, lst, item, price):
        if c.money < price:
            return False
        c.money -= price
        item["paid"] = price
        lst.append(item)
        return True

    @staticmethod
    def cancel(c, lst, item):
        if item in lst:
            lst.remove(item)
            c.money += item.get("paid", 0)

    def finish_building(self, c, item):
        p = item["prov"]
        if not (self.owner[p] == c.idx and self.controller[p] == c.idx):
            if item["kind"] in ("fort", "city", "silo"):
                c.money += item.get("paid", 0)
                return True
            p = self.build_spot(c, item["kind"])
            if p is None:
                return False
        arr = {"civ": self.civ, "mil": self.mil, "dock": self.dock, "fort": self.fort, "city": self.city,
               "silo": self.silo}[item["kind"]]
        mx = {"fort": FORT_MAX, "city": CITY_MAX, "silo": 1}.get(item["kind"])
        if mx is not None and arr[p] >= mx:
            c.money += item.get("paid", 0)
            return True
        arr[p] += 1
        if "paid" not in item:
            c.money -= BUILD[item["kind"]]["money"]
        if item["kind"] == "city":
            self.vp[p] += 2
        if self.human(c.tag):
            self.notify(c.tag, f"Построено: {BUILD[item['kind']]['name']}", (200, 200, 150))
        return True

    def __getstate__(self):
        st = self.__dict__.copy()
        st.pop("world", None)
        st.pop("_enter", None)
        st.pop("captures", None)
        st.pop("strikes", None)
        return st

    def save(self, name="save"):
        os.makedirs(SAVES, exist_ok=True)
        path = os.path.join(SAVES, name + ".sav")
        with open(path, "wb") as f:
            pickle.dump(self, f, protocol=pickle.HIGHEST_PROTOCOL)
        return path

    @staticmethod
    def load(world, name="save"):
        path = os.path.join(SAVES, name + ".sav")
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            g = pickle.load(f)
        if len(g.owner) != world.n_land:
            return None
        g.world = world
        g.dirty_all = True
        g.__dict__.pop("humans", None)
        g.__dict__.pop("offers", None)
        if "generals" not in g.__dict__:
            g.generals = {}
            g._recount()
            generals.make(g)
        old = g.__dict__.pop("plan", None)
        g.__dict__.setdefault("plans", {})
        if old:
            old.setdefault("arrows", [])
            g.plans.setdefault(g.player, old)
        if "silo" not in g.__dict__:
            g.silo = np.zeros(world.n_land, dtype=np.int8)
        if "city" not in g.__dict__:
            g.city = np.zeros(world.n_land, dtype=np.int8)
            for c in g.countries.values():
                c.money = 300.0 + 10 * c.civ
        g.__dict__.setdefault("news", [])
        g._vis_hour = -1
        g.__dict__.pop("_enter", None)
        g.captures = deque(maxlen=100)
        g.strikes = deque(maxlen=50)
        return g


def save_exists(name="save"):
    return os.path.exists(os.path.join(SAVES, name + ".sav"))
