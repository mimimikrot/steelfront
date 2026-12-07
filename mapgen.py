"""Сборка карты провинций из Natural Earth. Запускается один раз, результат кэшируется в data/."""
import json
import math
import os

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree

from settings import (CITIES_GEOJSON, COUNTRIES_GEOJSON, LAT_BOT, LAT_TOP, MAP_CACHE, MAP_META, MAP_SEED,
                      MAP_VERSION, MAP_W, MIN_ISLAND_PX, MIN_SEA_COMPONENT_PX, PROV_AREA_KM2, PROV_EXP, PROV_MAX,
                      PROV_MIN_PX, SEA_ZONES, CITY_TILE_POP, CITY_TILE_R)

R_EARTH = 6371.0


def _miller(lat):
    return 1.25 * np.log(np.tan(np.pi / 4 + 0.4 * np.radians(lat)))


Y_TOP = float(_miller(LAT_TOP))
Y_BOT = float(_miller(LAT_BOT))
SCALE = MAP_W / (2 * np.pi)
MAP_H = int(round((Y_TOP - Y_BOT) * SCALE))


def project(lon, lat):
    lon = np.asarray(lon, dtype=float)
    lat = np.clip(np.asarray(lat, dtype=float), -89.0, 89.0)
    return (np.radians(lon) + np.pi) * SCALE, (Y_TOP - _miller(lat)) * SCALE


def unproject(x, y):
    lon = np.degrees(np.asarray(x, dtype=float) / SCALE - np.pi)
    ym = Y_TOP - np.asarray(y, dtype=float) / SCALE
    return lon, np.degrees(2.5 * np.arctan(np.exp(0.8 * ym)) - 0.625 * np.pi)


def row_km2():
    """Площадь одного пикселя (км²) для каждой строки карты."""
    _, lat = unproject(0, np.arange(MAP_H) + 0.5)
    phi = np.radians(lat)
    return (2 * np.pi * R_EARTH * np.cos(phi) / MAP_W) * (R_EARTH * np.cos(0.8 * phi) / SCALE)


def cache_ok():
    if not (os.path.exists(MAP_CACHE) and os.path.exists(MAP_META)):
        return False
    try:
        with open(MAP_META, encoding="utf8") as f:
            return json.load(f).get("version") == MAP_VERSION
    except (OSError, ValueError):
        return False


def _rings(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    for poly in polys:
        yield poly[0], poly[1:]


def _ring_px(ring):
    a = np.asarray(ring, dtype=float)
    x, y = project(a[:, 0], a[:, 1])
    return list(zip(x.tolist(), y.tolist()))


def _shoelace(pts):
    a = np.asarray(pts)
    return 0.5 * abs(np.dot(a[:, 0], np.roll(a[:, 1], 1)) - np.dot(a[:, 1], np.roll(a[:, 0], 1)))


def _assign(points_xy, region, seeds_xy, seed_region):
    """Ближайшее зерно в том же регионе: регион кладём третьей координатой, далеко друг от друга."""
    big = 1e6
    tree = cKDTree(np.column_stack([seeds_xy, seed_region * big]))
    _, idx = tree.query(np.column_stack([points_xy, region * big]), k=1, workers=-1)
    return idx


def _lloyd(points_xy, region, seeds_xy, seed_region, iters):
    for _ in range(iters):
        idx = _assign(points_xy, region, seeds_xy, seed_region)
        n = np.bincount(idx, minlength=len(seeds_xy))
        sx = np.bincount(idx, points_xy[:, 0], minlength=len(seeds_xy))
        sy = np.bincount(idx, points_xy[:, 1], minlength=len(seeds_xy))
        ok = n > 0
        seeds_xy[ok, 0] = sx[ok] / n[ok]
        seeds_xy[ok, 1] = sy[ok] / n[ok]
    return _assign(points_xy, region, seeds_xy, seed_region)


def _read_cities():
    with open(CITIES_GEOJSON, encoding="utf8") as f:
        cfeats = json.load(f)["features"]
    out = []
    for ft in cfeats:
        p = ft["properties"]
        x, y = project(p["LONGITUDE"], p["LATITUDE"])
        if 0 <= int(x) < MAP_W and 0 <= int(y) < MAP_H:
            out.append({"name": p.get("NAME_RU") or p["NAME"], "pop": int(p.get("POP_MAX") or 0),
                        "capital": int(p.get("ADM0CAP") or 0) == 1, "x": float(x), "y": float(y),
                        "tag": p["ADM0_A3"]})
    return out


def _carve_cities(cities, region, lx, ly, land_idx):
    """Большие города и столицы — отдельные маленькие провинции (круг радиусом CITY_TILE_R)
    внутри своей провинции. Возвращает новые номера и первый номер плитки."""
    r = CITY_TILE_R
    li = np.full(region.shape, -1, dtype=np.int64)
    li[lx, ly] = land_idx
    cnt = np.bincount(land_idx).astype(np.int64)
    first = nxt = int(land_idx.max()) + 1
    taken = np.zeros(region.shape, dtype=bool)
    dx, dy = np.mgrid[-r:r + 1, -r:r + 1]
    dx, dy = dx.ravel(), dy.ravel()
    W, H = region.shape
    for c in sorted(cities, key=lambda c: -(c["pop"] * (4 if c["capital"] else 1))):
        if c["pop"] < CITY_TILE_POP and not c["capital"]:
            continue
        xi, yi = int(c["x"]), int(c["y"])
        if region[xi, yi] < 0 or taken[max(0, xi - 2 * r):xi + 2 * r + 1, max(0, yi - 2 * r):yi + 2 * r + 1].any():
            continue
        xs, ys = dx + xi, dy + yi
        ok = (xs >= 0) & (xs < W) & (ys >= 0) & (ys < H)
        xs, ys = xs[ok], ys[ok]
        m = (region[xs, ys] == region[xi, yi]) & (li[xs, ys] >= 0)
        xs, ys = xs[m], ys[m]
        base = li[xi, yi]
        if len(xs) < 5 or cnt[base] - len(xs) < 30:
            continue
        cnt[base] -= len(xs)
        li[xs, ys] = nxt
        taken[xs, ys] = True
        nxt += 1
    return li[lx, ly], first


def build(progress=lambda text, frac: None):
    rng = np.random.default_rng(MAP_SEED)
    progress("Читаю границы стран…", 0.02)
    with open(COUNTRIES_GEOJSON, encoding="utf8") as f:
        feats = [ft for ft in json.load(f)["features"] if ft["properties"]["ADM0_A3"] != "ATA"]

    countries = []
    shapes = []
    for ft in feats:
        p = ft["properties"]
        rings = [(_ring_px(ext), [_ring_px(h) for h in holes]) for ext, holes in _rings(ft["geometry"])]
        shapes.append(rings)
        countries.append({
            "tag": p["ADM0_A3"], "sov": p["SOV_A3"], "type": p["TYPE"],
            "name": p.get("NAME_RU") or p["NAME"], "name_en": p["NAME_EN"] or p["NAME"],
            "pop": int(p.get("POP_EST") or 0), "gdp": int(p.get("GDP_MD") or 0),
            "continent": p.get("CONTINENT", ""), "mapcolor": int(p.get("MAPCOLOR9") or 1),
        })

    progress("Рисую страны…", 0.08)
    img = Image.new("I", (MAP_W, MAP_H), 0)
    draw = ImageDraw.Draw(img)
    order = sorted(range(len(shapes)), key=lambda i: -sum(_shoelace(e) for e, _ in shapes[i]))
    for i in order:
        for ext, holes in shapes[i]:
            if len(ext) >= 3:
                draw.polygon(ext, fill=i + 1)
            for h in holes:
                if len(h) >= 3:
                    draw.polygon(h, fill=0)
    cid = np.array(img, dtype=np.int32).T - 1

    progress("Делю сушу на регионы…", 0.18)
    km2 = row_km2()
    region = np.full(cid.shape, -1, dtype=np.int32)
    region_country = []
    country_area = np.zeros(len(countries))
    for ci, sl in enumerate(ndimage.find_objects(cid + 1)):
        if sl is None:
            continue
        sub = cid[sl] == ci
        country_area[ci] = (sub * km2[sl[1]][None, :]).sum()
        lab, n = ndimage.label(sub)
        if n == 0:
            continue
        sizes = np.bincount(lab.ravel())[1:]
        biggest = int(np.argmax(sizes))
        for k in range(n):
            if sizes[k] < MIN_ISLAND_PX and k != biggest:
                continue
            m = lab == k + 1
            view = region[sl]
            view[m] = len(region_country)
            region_country.append(ci)
    tiny = np.bincount(region[region >= 0], minlength=len(region_country)) < 3
    region[(region >= 0) & tiny[np.maximum(region, 0)]] = -1
    land = region >= 0
    region_country = np.array(region_country, dtype=np.int32)

    progress("Размещаю провинции…", 0.28)
    lx, ly = np.nonzero(land)
    lreg = region[lx, ly]
    reg_px = np.bincount(lreg, minlength=len(region_country))
    seeds, seed_reg = [], []
    order_px = np.argsort(lreg, kind="stable")
    starts = np.concatenate([[0], np.cumsum(reg_px)])
    for ci in range(len(countries)):
        regs = np.nonzero((region_country == ci) & (reg_px > 0))[0]
        if len(regs) == 0:
            continue
        total = int(np.clip(round((country_area[ci] / PROV_AREA_KM2) ** PROV_EXP), 1, PROV_MAX))
        px = reg_px[regs]
        share = np.maximum(1, np.round(total * px / px.sum())).astype(int)
        share = np.minimum(share, np.maximum(1, px // PROV_MIN_PX))
        for r, k in zip(regs, share):
            pix = order_px[starts[r]:starts[r + 1]]
            pick = rng.choice(pix, size=int(k), replace=False)
            seeds.extend(zip(lx[pick], ly[pick]))
            seed_reg.extend([r] * int(k))
    seeds = np.array(seeds, dtype=float)
    seed_reg = np.array(seed_reg, dtype=float)
    pts = np.column_stack([lx, ly]).astype(float)
    land_idx = _lloyd(pts, lreg.astype(float), seeds, seed_reg, iters=3)

    progress("Вырезаю города-плитки…", 0.45)
    raw_cities = _read_cities()
    land_idx, first_tile = _carve_cities(raw_cities, region, lx, ly, land_idx)

    progress("Размечаю моря…", 0.5)
    water = ~land
    wlab, wn = ndimage.label(water)
    wsizes = np.bincount(wlab.ravel())
    big_comps = [k for k in range(1, wn + 1) if wsizes[k] >= MIN_SEA_COMPONENT_PX]
    dist = ndimage.distance_transform_edt(water)
    sx, sy = np.nonzero(np.isin(wlab, big_comps))
    sreg = wlab[sx, sy]
    weight = 1.0 / (12.0 + dist[sx, sy])
    comp_total = {k: wsizes[k] for k in big_comps}
    all_px = sum(comp_total.values())
    sseeds, sseed_reg = [], []
    for k in big_comps:
        sel = np.nonzero(sreg == k)[0]
        n = max(1, int(round(SEA_ZONES * comp_total[k] / all_px)))
        n = min(n, max(1, len(sel) // 200))
        w = weight[sel] / weight[sel].sum()
        pick = rng.choice(sel, size=n, replace=False, p=w)
        sseeds.extend(zip(sx[pick], sy[pick]))
        sseed_reg.extend([k] * n)
    sseeds = np.array(sseeds, dtype=float)
    spts = np.column_stack([sx, sy]).astype(float)
    sea_idx = _lloyd(spts, sreg.astype(float), sseeds, np.array(sseed_reg, dtype=float), iters=2)

    progress("Собираю сетку провинций…", 0.66)
    pid = np.full(cid.shape, -1, dtype=np.int32)
    uniq, land_ids = np.unique(land_idx, return_inverse=True)
    tile_ids = set(np.nonzero(uniq >= first_tile)[0].tolist())
    n_land = int(land_ids.max()) + 1
    pid[lx, ly] = land_ids
    _, sea_ids = np.unique(sea_idx, return_inverse=True)
    pid[sx, sy] = n_land + sea_ids
    n_prov = n_land + int(sea_ids.max()) + 1

    prov_country = np.full(n_prov, -1, dtype=np.int32)
    prov_country[land_ids] = region_country[lreg]

    progress("Считаю центры и соседей…", 0.74)
    X, Y = np.nonzero(pid >= 0)
    P = pid[X, Y]
    cnt = np.bincount(P, minlength=n_prov)
    mx = np.bincount(P, X, minlength=n_prov) / np.maximum(cnt, 1)
    my = np.bincount(P, Y, minlength=n_prov) / np.maximum(cnt, 1)
    d2 = (X - mx[P]) ** 2 + (Y - my[P]) ** 2
    o = np.lexsort((d2, P))
    first = np.unique(P[o], return_index=True)[1]
    cx, cy = X[o][first], Y[o][first]
    area = np.bincount(P, km2[Y], minlength=n_prov)
    bbox = np.zeros((n_prov, 4), dtype=np.int32)
    bbox[:, 0] = ndimage.minimum(X, P, np.arange(n_prov))
    bbox[:, 1] = ndimage.minimum(Y, P, np.arange(n_prov))
    bbox[:, 2] = ndimage.maximum(X, P, np.arange(n_prov)) + 1
    bbox[:, 3] = ndimage.maximum(Y, P, np.arange(n_prov)) + 1
    lon, lat = unproject(cx + 0.5, cy + 0.5)

    pairs = []
    for a, b in ((pid[:-1, :], pid[1:, :]), (pid[:, :-1], pid[:, 1:]), (pid[-1:, :], pid[:1, :])):
        m = (a != b) & (a >= 0) & (b >= 0)
        lo = np.minimum(a[m], b[m]).astype(np.int64)
        hi = np.maximum(a[m], b[m]).astype(np.int64)
        pairs.append(lo * n_prov + hi)
    code = np.unique(np.concatenate(pairs))
    adj = np.column_stack([code // n_prov, code % n_prov]).astype(np.int32)

    progress("Расставляю города…", 0.86)
    cities = {}
    for p in raw_cities:
        x, y = p["x"], p["y"]
        xi, yi = int(x), int(y)
        prov = -1
        for r in range(0, 5):
            win = pid[max(0, xi - r):xi + r + 1, max(0, yi - r):yi + r + 1]
            landwin = win[(win >= 0) & (win < n_land)]
            if landwin.size:
                prov = int(landwin.flat[0]) if r == 0 else int(np.bincount(landwin).argmax())
                break
        if prov < 0:
            continue
        pop, cap = p["pop"], p["capital"]
        old = cities.get(prov)
        score = pop * (4 if cap else 1)
        if old is None or score > old["score"]:
            cities[prov] = {"name": p["name"], "pop": pop, "capital": cap, "tile": prov in tile_ids,
                            "x": float(x), "y": float(y), "score": score, "tag": p["tag"]}

    progress("Сохраняю кэш…", 0.95)
    np.savez_compressed(MAP_CACHE, pid=pid, prov_country=prov_country, cx=cx.astype(np.int32),
                        cy=cy.astype(np.int32), lon=lon, lat=lat, area=area, px=cnt.astype(np.int32),
                        bbox=bbox, adj=adj)
    meta = {"version": MAP_VERSION, "w": MAP_W, "h": MAP_H, "n_land": n_land, "n_prov": n_prov,
            "countries": countries, "cities": {str(k): v for k, v in cities.items()}}
    with open(MAP_META, "w", encoding="utf8") as f:
        json.dump(meta, f, ensure_ascii=False)
    progress("Готово", 1.0)
    return n_land, n_prov - n_land


if __name__ == "__main__":
    import time
    t = time.time()
    land, sea = build(lambda s, fr: print(f"[{fr:4.0%}] {s}", flush=True))
    print(f"суша: {land} провинций, море: {sea} зон, {time.time() - t:.1f} с, карта {MAP_W}x{MAP_H}")
