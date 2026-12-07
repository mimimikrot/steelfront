"""ИИ стран: экономика, фронт, десанты, флот."""
from collections import deque

import numpy as np

from country import CIV_PER_PROJECT, DOCK_PER_SHIP, MIL_PER_LINE
from techs import TECHS

PREF = {"industry": 3, "doctrine": 2, "inf": 2, "armor": 1.5, "art": 1.2, "at": 1.2, "naval": 0.8, "missile": 1.2,
        "drone": 1.5}
SHIP_W = {"destroyer": 40, "submarine": 25, "cruiser": 20, "battleship": 8, "carrier": 7}


def daily(game):
    day = (game.date - game.start_date).days
    me = game.countries.get(game.player)
    if me and me.alive and getattr(game, "auto_front", False) and game.enemies[me.tag] and (day + me.idx) % 2 == 0:
        military(game, me, day, invasions=False)
    if game.sc.get("ai_aggression") and day % 30 == 15:
        aggression(game)
    if day % 30 == 20:
        diplomacy(game)


def diplomacy(game):
    """Раз в месяц: проигрывающие зовут союзников, затяжные войны кончаются миром, слабый просит игрока о мире."""
    rng = game.rng
    for c in list(game.countries.values()):
        if not c.alive or c.tag == game.player or c.overlord or not game.enemies[c.tag]:
            continue
        mine = game.war_score(c.tag)
        foes = {game.boss(e) for e in game.enemies[c.tag]}
        for e in sorted(foes):
            if not game.at_war(c.tag, e) or not game.countries[e].alive:
                continue
            theirs = game.war_score(e)
            if e == game.player:
                pending = any(n["options"] and n["tag"] == c.tag for n in game.news)
                if mine < 0.75 and theirs > 0.9 and not pending and not game._cooldown(c.tag, e, "peace_offer", 90):
                    game.add_news("Предложение мира", f"{c.name} проигрывает и просит мира. Оккупированные земли "
                                  "вернутся хозяевам.\n\nКак поступить?", c.tag,
                                  options=[("Принять мир", ("peace", e, c.tag, "")), ("Воевать дальше", None)])
                continue
            since = game.__dict__.get("war_since", {}).get(frozenset((c.tag, e)), game.start_date)
            scripted = any({c.tag, e} == {game.boss(x), game.boss(y)} for x, y in game.sc["wars"]
                           if x in game.countries and y in game.countries)
            if c.tag < e and (game.date - since).days > (365 if scripted else 180) \
                    and mine > 0.85 and theirs > 0.85 and rng.random() < 0.15:
                game.make_peace(c.tag, e)
        if game.enemies[c.tag] and mine < 0.85:
            strongest = max((game.boss(e) for e in game.enemies[c.tag]), key=game.power)
            game.call_allies(c.tag, strongest)


def hourly(game):
    """Страны думают раз в сутки, но каждая в свой час — чтобы смена дня не подтормаживала игру."""
    day = (game.date - game.start_date).days
    slot = game.hour % 24
    for c in list(game.countries.values()):
        if not c.alive or c.tag == game.player or c.idx % 24 != slot:
            continue
        at_war = bool(game.enemies[c.tag])
        k = c.idx
        if (day + k) % 5 == 0:
            economy(game, c, at_war)
        if at_war:
            if (day + k) % 2 == 0:
                military(game, c, day)
            strikes(game, c)
            if (day + k) % 3 == 0:
                navy(game, c)
        elif (day + k) % 12 == 0:
            garrison(game, c)


def strikes(game, c):
    """Раз в день по возможности: ракета по скоплению врага, дроны — по фронту."""
    n = game.world.n_land
    targets = [d.prov for t in game.enemies[c.tag] for d in game.by_owner.get(t, ())
               if d.prov < n and game.at_war(c.tag, game.ctag(d.prov))]
    if not targets:
        return
    bases = game.silos(c) if c.has_unit("missile") and c.money > 400 else []
    reach = [p for p in targets[:80] if any(game.in_range(c, b, p) for b in bases)]
    if reach:
        game.strike(c.tag, "missile", max(reach, key=lambda p: len(game.prov_units.get(p, ()))))
    if c.has_unit("fpv") and c.money > 250:
        front = [p for p in targets[:60] if game.strike_reach(c, p)]
        if front:
            game.strike(c.tag, "fpv", game.rng.choice(front))


def _idx(game, tags):
    return {game.countries[t].idx for t in tags if t in game.countries}


def economy(game, c, at_war):
    rng = game.rng
    while len(c.research) < c.slots:
        opts = [t for t in TECHS.values() if c.can_research(t["id"])]
        if not opts:
            break
        t = min(opts, key=lambda t: t["year"] - PREF.get(t["cat"], 1) * 3 + rng.random() * 6)
        c.start_research(t["id"])

    if at_war and c.has_unit("missile") and c.money > 900 and not game.silo[game.owner == c.idx].any() \
            and not any(it["kind"] == "silo" for it in c.construction):
        front = frontline(game, c, own_only=True)
        if front and game.queue_build(c, "silo", int(game.rng.choice(front))):
            c.construction.insert(0, c.construction.pop())

    while len(c.construction) < max(1, c.civ // CIV_PER_PROJECT):
        r = rng.random()
        prov = None
        if at_war and r < 0.15:
            front = frontline(game, c, own_only=True)
            if not front:
                break
            kind, prov = "fort", rng.choice(front)
        elif c.major and c.dock < max(1, c.mil // 4) and r < 0.35:
            kind = "dock"
        elif c.civ < c.mil * 1.3 and not at_war:
            kind = "civ"
        else:
            kind = "mil"
        if not game.queue_build(c, kind, prov):
            break

    if c.mil > 0:
        divs = len(game.by_owner.get(c.tag, ()))
        provs = int((game.controller == c.idx).sum())
        target = min(int(provs * 0.85), int(8 + c.mil * (3.0 if at_war else 1.8)))
        lines = -(-c.mil // MIL_PER_LINE)
        base_mix = game.sc["nations"].get(c.tag, {}).get("mix", game.sc["mix"])
        mix = {u: w for u, w in base_mix.items() if c.has_unit(u)} or {"infantry": 1}
        broke = c.money < 0 or (c.income < 0 and c.money < 300)
        while len(c.production) < lines and divs + len(c.production) < target and c.manpower > 10 and not broke:
            ut = rng.choices(list(mix), weights=list(mix.values()))[0]
            c.production.append({"utype": ut, "progress": 0.0})

    if c.dock > 0:
        ships = sum(len(f.ships) for f in game.fleets.values() if f.owner == c.tag)
        opts = {s: w for s, w in SHIP_W.items() if c.has_unit(s) and (c.major or s in ("destroyer", "submarine"))}
        while opts and len(c.shipyard) < max(1, c.dock // DOCK_PER_SHIP) and ships + len(c.shipyard) < 6 + c.dock * 3:
            c.shipyard.append({"stype": rng.choices(list(opts), weights=list(opts.values()))[0], "progress": 0.0})


def frontline(game, c, own_only=False):
    W = game.world
    n = W.n_land
    ctrl = game.controller
    enemy = _idx(game, game.enemies[c.tag])
    mine = {c.idx} if own_only else _idx(game, game.side(c.tag)) | {c.idx}
    is_mine = np.isin(ctrl, list(mine))
    is_en = np.isin(ctrl, list(enemy))
    a, b = W.adj_a, W.adj_b
    land = (a < n) & (b < n)
    a, b = a[land], b[land]
    front = np.zeros(n, dtype=bool)
    front[a[is_mine[a] & is_en[b]]] = True
    front[b[is_mine[b] & is_en[a]]] = True
    return np.nonzero(front)[0].tolist()


def route_to(game, c, movers, sources, limit=1500, max_retries=3):
    """Каждая дивизия идёт к ближайшей ещё не занятой цели (по своей/союзной земле).
    Одна общая волна от всех дивизий сразу: каждая клетка достаётся ближайшей дивизии — это в десятки раз
    быстрее, чем отдельный поиск для каждой. Кого волна соседей заперла — ищет отдельно (не больше 3)."""
    W = game.world
    n = W.n_land
    ctrl = game.controller
    allies = _idx(game, game.side(c.tag)) | {c.idx}
    ok = np.isin(ctrl, list(allies))
    targets = set(sources)
    movers = movers[:60]
    parent, owner, q, done = {}, {}, deque(), set()
    for i, d in enumerate(movers):
        if d.prov not in parent:
            parent[d.prov], owner[d.prov] = None, i
            q.append(d.prov)
    while q and targets and len(done) < len(movers):
        p = q.popleft()
        i = owner[p]
        if i in done:
            continue
        d = movers[i]
        if p in targets and p != d.prov:
            targets.discard(p)
            done.add(i)
            path = []
            while p != d.prov:
                path.append(p)
                p = parent[p]
            game.assign_path(d, path[::-1])
            continue
        for r, _ in W.nbrs[p]:
            if r < n and ok[r] and (r not in parent or owner[r] in done):
                parent[r], owner[r] = p, i
                q.append(r)
    stranded, retries = [], 0
    for i, d in enumerate(movers):
        if i in done or not targets or d.prov in targets:
            continue
        if retries < max_retries:
            retries += 1
            if _route_one(game, d, targets, ok, limit):
                continue
        stranded.append(d)
    return stranded


def _route_one(game, d, targets, ok, limit):
    W = game.world
    n = W.n_land
    parent, q = {d.prov: None}, deque([d.prov])
    while q and len(parent) < limit:
        p = q.popleft()
        if p in targets and p != d.prov:
            targets.discard(p)
            path = []
            while p != d.prov:
                path.append(p)
                p = parent[p]
            game.assign_path(d, path[::-1])
            return True
        for r, _ in W.nbrs[p]:
            if r < n and r not in parent and ok[r]:
                parent[r] = p
                q.append(r)
    return False


def military(game, c, day, invasions=True):
    W = game.world
    n = W.n_land
    rng = game.rng
    ctrl = game.controller
    enemy = _idx(game, game.enemies[c.tag])
    plan = game.plan if c.tag == game.player and game.plan and game.plan["active"] else None
    idle = [d for d in game.by_owner.get(c.tag, ()) if d.id in game.divisions and not d.path
            and d.attacking is None and d.prov < n and not (plan and d.id in plan["divs"])]
    if not idle:
        return
    if c.tag != game.player:
        idle = defend_capital(game, c, idle)
    movers, near = [], {}
    for d in idle:
        en = [q for q, _ in W.nbrs[d.prov] if q < n and ctrl[q] in enemy]
        if not en:
            movers.append(d)
            continue
        empty = [q for q in en if not game.enemy_in(q, c.tag)]
        safe = [q for q in empty if not any(game.enemy_in(r, c.tag) for r, _ in W.nbrs[q] if r < n)]
        if safe or (empty and rng.random() < 0.25):
            empty = safe or empty
            game.set_path(d, rng.choice(empty), allow_sea=False)
            continue
        s = c.stats(d.utype)
        if d.org >= 0.7 * s["org"]:
            for q in en:
                if q not in empty:
                    near.setdefault(q, []).append(d)
    used = set()
    for q, ds in sorted(near.items(), key=lambda kv: -len(kv[1])):
        ds = [d for d in ds if d.id not in used]
        if not ds:
            continue
        e = game.enemy_in(q, c.tag)
        es = game.countries[e.owner].stats(e.utype)
        defense = (0.5 + 0.5 * e.org / es["org"]) * es["df"] * (1 + 0.12 * game.fort[q]) * 1.25             * game.sc.get("def_mult", 1.0)
        power = sum(c.stats(d.utype)["sa"] * (1 - es["hard"]) + c.stats(d.utype)["ha"] * es["hard"] for d in ds)
        if power > 0.75 * defense or rng.random() < 0.05:
            for d in ds:
                used.add(d.id)
                game.set_path(d, q, allow_sea=False)
    if not movers:
        return
    front = frontline(game, c)
    free = [p for p in front if not game.prov_units.get(p)]
    danger = [p for p in free if any(r < n and game.enemy_in(r, c.tag) for r, _ in W.nbrs[p])]
    if danger:
        stranded = route_to(game, c, movers, danger, max_retries=0)
        rest = [p for p in free if p not in set(danger)]
        stranded = route_to(game, c, stranded, rest or front) if stranded else []
    else:
        stranded = route_to(game, c, movers, free or front) if front else movers
    if invasions and stranded and (day + c.idx) % 45 < 2:
        invade(game, c, stranded)


def defend_capital(game, c, idle, radius=3):
    """Главная цель на войне — не отдать столицу: гарнизон в ней всегда, а если враг близко —
    стягиваем к ней ближайшие свободные дивизии. Возвращает дивизии, которые остались свободны."""
    W = game.world
    n = W.n_land
    cap = c.capital
    enemy = _idx(game, game.enemies[c.tag])
    ring, seen, q, danger = [], {cap}, deque([(cap, 0)]), False
    while q:
        p, dist = q.popleft()
        ring.append(p)
        if game.controller[p] in enemy or game.enemy_in(p, c.tag):
            danger = True
        if dist < radius:
            for r, _ in W.nbrs[p]:
                if r < n and r not in seen:
                    seen.add(r)
                    q.append((r, dist + 1))
    mine = [p for p in ring if game.controller[p] == c.idx]
    if not danger:
        mine = [cap] if game.controller[cap] == c.idx else []
    held = set(mine) if danger else {cap}
    idle = [d for d in idle if d.prov not in held]
    need = [p for p in mine if not game.stationed(p)][:4 if danger else 1]
    if not need:
        return idle
    x, y = W.lon[cap], W.lat[cap]
    near = sorted(idle, key=lambda d: (W.lon[d.prov] - x) ** 2 + (W.lat[d.prov] - y) ** 2)[:len(need) * 2]
    stranded = route_to(game, c, near, need)
    sent = {d.id for d in near if d.path}
    return [d for d in idle if d.id not in sent or d in stranded]


def invade(game, c, stranded):
    W = game.world
    n = W.n_land
    enemy = _idx(game, game.enemies[c.tag])
    if c.dock == 0 and not any(f.owner == c.tag for f in game.fleets.values()):
        return
    coast = np.nonzero(W.coastal[:n] & np.isin(game.controller, list(enemy)))[0]
    if len(coast) == 0:
        return
    lat0, lon0 = np.radians(W.lat[c.capital]), W.lon[c.capital]
    la = np.radians(W.lat[coast])
    dl = np.radians(W.lon[coast] - lon0)
    dist = np.arccos(np.clip(np.sin(la) * np.sin(lat0) + np.cos(la) * np.cos(lat0) * np.cos(dl), -1, 1))
    empty = np.array([0.0 if not game.prov_units.get(int(p)) else 1.0 for p in coast])
    target = int(coast[np.argmin(dist + empty)])
    for d in stranded[:min(6, max(2, len(stranded) // 5))]:
        game.set_path(d, target, allow_sea=True)


def garrison(game, c):
    W = game.world
    n = W.n_land
    ctrl = game.controller
    mine = np.nonzero(ctrl == c.idx)[0].tolist()
    border = [p for p in mine if any(q < n and ctrl[q] != c.idx for q, _ in W.nbrs[p])]
    if not border:
        return
    bset = set(border)
    idle = [d for d in game.by_owner.get(c.tag, ()) if d.id in game.divisions and not d.path
            and d.prov < n and d.prov not in bset]
    if idle:
        free = [p for p in border if not game.prov_units.get(p)]
        if free:
            route_to(game, c, idle, free)


def navy(game, c):
    W = game.world
    mine = [f for f in game.fleets.values() if f.owner == c.tag and not f.path]
    foes = [g for g in game.fleets.values() if game.at_war(c.tag, g.owner)]
    home = game.naval_base(c)
    enemy_ports = {game.naval_base(game.countries[t]) for t in game.enemies[c.tag] if game.countries[t].alive}
    for f in mine:
        hp = sum(s.hp for s in f.ships)
        mx = sum(c.sstats(s.stype)["hp"] for s in f.ships)
        if hp < 0.5 * mx:
            if home is not None:
                game.order_fleet(f.id, home)
            continue
        power = game.fleet_power(f)
        best, bd = None, 3000.0
        for g in foes:
            if g.zone not in enemy_ports and game.fleet_power(g) < power * 0.9:
                km = W.km(f.zone, g.zone)
                if km < bd:
                    best, bd = g, km
        if best is not None:
            game.order_fleet(f.id, best.zone)


def aggression(game):
    W = game.world
    n = W.n_land
    rng = game.rng
    ctrl = game.controller
    for c in list(game.countries.values()):
        if not c.alive or not c.major or c.tag == game.player or game.enemies[c.tag] or rng.random() > 0.04:
            continue
        mine = np.nonzero(ctrl == c.idx)[0].tolist()
        nb = {game.tags[ctrl[q]] for p in mine for q, _ in W.nbrs[p] if q < n and ctrl[q] != c.idx}
        my = len(game.by_owner.get(c.tag, ()))
        cands = [t for t in nb if game.countries[t].alive and not game.allied(c.tag, t) and not game.countries[t].overlord
                 and len(game.by_owner.get(t, ())) < 0.6 * my]
        if cands:
            game.declare_war(c.tag, rng.choice(cands), call_chance=0.3)
