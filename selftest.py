import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import mapgen
from game import Game, absorb
from scenarios import SCENARIOS
from units import LAND

if not mapgen.cache_ok():
    mapgen.build(lambda s, f: print(f"[{f:4.0%}] {s}"))
from worldmap import WorldMap

W = WorldMap()


def invariants(g):
    for d in g.divisions.values():
        assert d.id in g.divisions
        if d.prov < W.n_land:
            assert d.id in g.prov_units[d.prov], (d.id, d.prov)
    for p, lst in g.prov_units.items():
        for i in lst:
            assert g.divisions[i].prov == p
    assert (g.controller >= 0).all()


def test_absorb():
    assert abs(absorb(5, 10) - 0.5) < 1e-9
    assert abs(absorb(20, 10) - 5.0) < 1e-9


def test_one_per_tile_at_start():
    for mode in SCENARIOS:
        g = Game(W, mode, seed=1)
        assert max((len(v) for v in g.prov_units.values()), default=0) <= 1, mode


def test_combat_and_capture():
    g = Game(W, "ww2", seed=2)
    g.player, g.auto_front = "DEU", False
    deu, pol = g.countries["DEU"], g.countries["POL"]
    n = W.n_land
    pair = next((p, q) for p in range(n) if g.owner[p] == deu.idx
                for q, _ in W.nbrs[p] if q < n and g.owner[q] == pol.idx)
    p, q = pair
    for prov in (p, q):
        for i in list(g.prov_units.get(prov, ())):
            g._remove_div(g.divisions[i])
    tanks = [g._new_division(deu, "tank", p)]
    for r, _ in W.nbrs[q]:
        if r < n and g.owner[r] == deu.idx and r != p and not g.prov_units.get(r):
            tanks.append(g._new_division(deu, "tank", r))
            break
    inf = g._new_division(pol, "infantry", q)
    for t in tanks:
        assert g.set_path(t, q, allow_sea=False)
    for _ in range(24 * 25):
        g.step_hour()
        if g.ctag(q) == "DEU":
            break
    assert g.ctag(q) == "DEU", "танки должны взять провинцию"
    assert inf.id not in g.divisions or g.divisions[inf.id].prov != q
    invariants(g)


def test_simulation_all_modes():
    for mode in SCENARIOS:
        g = Game(W, mode, seed=3)
        g.player = SCENARIOS[mode]["majors"][0]
        n0 = len(g.divisions)
        t = time.time()
        for _ in range(24 * 90):
            g.step_hour()
        invariants(g)
        alive = sum(c.alive for c in g.countries.values())
        print(f"  {mode}: {g.date:%d.%m.%Y} дивизий {n0}->{len(g.divisions)}, флотов {len(g.fleets)}, "
              f"стран {alive}, 90 дней за {time.time() - t:.1f} с")


def test_player_economy():
    g = Game(W, "ww2", seed=4)
    g.player = "ITA"
    c = g.countries["ITA"]
    assert g.queue_build(c, "civ")
    c.production.append({"utype": "infantry", "progress": 0.0})
    tid = next(t for t in ["tank3", "inf5", "art4", "at3"] if c.can_research(t))
    assert c.start_research(tid)
    before = len([d for d in g.divisions.values() if d.owner == "ITA"])
    for _ in range(24 * 30):
        g.step_hour()
    after = len([d for d in g.divisions.values() if d.owner == "ITA"])
    assert after >= before + 1 or c.manpower < LAND["infantry"]["mp"], "дивизия должна выйти с линии"
    assert c.construction[0]["progress"] > 0


def test_save_load():
    g = Game(W, "ww1", seed=5)
    g.player = "DEU"
    for _ in range(48):
        g.step_hour()
    g.save("_selftest")
    g2 = Game.load(W, "_selftest")
    os.remove(os.path.join(os.path.dirname(os.path.abspath(__file__)), "saves", "_selftest.sav"))
    assert g2.date == g.date and len(g2.divisions) == len(g.divisions)
    g2.step_hour()


def test_puppets():
    g = Game(W, "ww2", seed=9)
    raj = g.countries["RAJ"]
    assert raj.overlord == "GBR" and raj.faction == g.countries["GBR"].faction
    assert g.at_war("RAJ", "DEU") and g.allied("RAJ", "FRA")
    assert not g.declare_war("SVK", "HUN"), "марионетка не объявляет войн сама"
    assert not g.join_faction("RAJ", "Ось")
    g.make_peace("GBR", "DEU")
    assert not g.at_war("RAJ", "DEU") and not g.at_war("GBR", "SVK")
    g.declare_war("JPN", "PHL")
    assert g.at_war("JPN", "USA") and g.at_war("MAN", "PHL")
    g.leave_faction("GBR")
    assert g.countries["RAJ"].faction is None
    g._capitulate(g.countries["USA"])
    assert g.countries["PHL"].overlord is None, "павший хозяин освобождает марионетку"


def test_alliances_and_requests():
    g = Game(W, "modern", seed=3)
    g.player = "KAZ"
    g.alliances = {frozenset(("KAZ", "MNG"))}
    assert g.allied("KAZ", "MNG") and not g.declare_war("KAZ", "MNG")
    g.declare_war("CHN", "MNG", call_chance=0.0)
    assert not g.at_war("KAZ", "CHN"), "игрока не втягивают — спрашивают"
    ask = g.news[-1]
    assert ask["options"][0][1][0] == "help"
    g.news[:] = [ask]
    g.answer_news(ask["options"][0][1], ask)
    assert g.at_war("KAZ", "CHN") and g.helpers[("KAZ", "CHN")] == "MNG"
    chn = g.countries["CHN"].idx
    p = next(p for p in range(W.n_land) if g.controller[p] == chn)
    g._capture(p, "KAZ")
    assert g.ctag(p) == "MNG"
    g.break_alliance("KAZ", "MNG")
    assert not g.allied("KAZ", "MNG")
    nato = g.factions["НАТО"]["members"]
    g.declare_war("RUS", "POL", call_chance=0.0)
    assert not any(g.at_war("RUS", t) for t in nato if t not in g.bloc("POL")), "при шансе 0 фракция не помогает"
    g.req_cd = {}
    before = int((g.owner == g.countries["RUS"].idx).sum())
    g.rng.random = lambda: 0.0
    ok, _ = g.request("RUS", "GEO", "prov", 2)
    assert ok and int((g.owner == g.countries["RUS"].idx).sum()) == before + 2
    assert not g.request("RUS", "GEO", "prov", 2)[0], "повторный запрос — только через 30 дней"


def test_terrain_generals_plan_fog():
    import generals
    assert (W.terrain == 2).sum() > 100 and (W.terrain == 0).sum() > 1000, "есть и горы, и равнины"
    g = Game(W, "ww2", seed=11)
    g.player = "DEU"
    deu = g.countries["DEU"]
    gens = generals.of_country(g, "DEU")
    assert gens and all(gg["name"] for gg in gens), "у великих держав есть генералы"
    d = g.by_owner["DEU"][0]
    generals.release(g, gens[0]["id"])
    for gg in gens:
        generals.release(g, gg["id"])
    assert generals.assign(g, gens[0]["id"], [d.id]) == 1 and generals.get(g, d) is gens[0]
    ok, _ = generals.hire(g, deu)
    assert ok and len(generals.of_country(g, "DEU")) == len(gens) + 1
    losses = []
    p = g.countries["POL"].capital
    saved = W.terrain[p]
    for t in (0, 2):
        W.terrain[p] = t
        g2 = Game(W, "ww2", seed=12)
        g2.player = "DEU"
        a = next(q for q, _ in W.nbrs[p] if q < W.n_land)
        A = g2._new_division(deu, "tank", a)
        D = g2._new_division(g2.countries["POL"], "infantry", p)
        g2.rng.uniform = lambda lo, hi: 1.0
        g2._fight([A], D, p)
        losses.append(g2.countries["POL"].stats("infantry")["org"] - D.org)
    W.terrain[p] = saved
    assert losses[1] < losses[0], f"в горах обороняться легче: {losses}"
    targets = g.border_provinces("DEU", "POL")[:3]
    assert targets and all(g.plan_toggle(p) for p in targets)
    assert not g.plan_toggle(deu.capital), "своя провинция не цель"
    for i in list(g.divisions):
        g.divisions[i].path = []
    g.auto_front = False
    assert g.plan_set_divs([dd.id for dd in g.by_owner["DEU"][:6]]) == 6
    g.plan["active"] = True
    g._run_plan()
    assert any(g.divisions[i].path for i in g.plan["divs"]), "дивизии плана получили приказ"
    assert g.visible() is None
    g.difficulty = "hardcore"
    vis = g.visible()
    assert vis[deu.capital] and not vis[g.countries["USA"].capital], "столицу США из Германии не видно"
    assert not g.can_see("USA", g.countries["USA"].capital) and g.can_see("DEU", deu.capital)
    for _ in range(24):
        g.step_hour()
    invariants(g)


def test_formables():
    import formables
    g = Game(W, "ww2", seed=13)
    g.player = "ITA"
    assert "rome" in formables.available(g, "ITA") and not formables.can_form(g, "ITA", "rome")
    ita = g.countries["ITA"]
    provs = formables.region(g, "rome")
    g.controller[provs] = ita.idx
    ok, _ = formables.form(g, "ITA", "rome")
    assert ok and ita.name == "Римская империя" and (g.owner[provs] == ita.idx).all()
    assert ita.bonus.get("att", 0) >= 0.1 and "rome" not in formables.available(g, "GRC")
    assert not formables.form(g, "ITA", "rome")[0], "дважды нельзя"
    for _ in range(48):
        g.step_hour()
    invariants(g)


def test_money_cities_capital_news():
    from country import BUILD, MAX_CAP_MOVES
    from units import rank, vet_mult
    g = Game(W, "ww2", seed=21)
    g.player = "POL"
    pol, deu = g.countries["POL"], g.countries["DEU"]
    m0 = pol.money
    g.daily()
    assert pol.money != m0 and abs(pol.money - m0 - pol.income) < 1e-6, "доход начисляется раз в день"
    p = pol.capital
    vp0 = int(g.vp[p])
    pol.money = 10
    assert not g.queue_build(pol, "city", p), "без денег не заказать"
    pol.money = 1000
    assert g.queue_build(pol, "city", p) and not g.queue_build(pol, "city", -1)
    assert pol.money == 1000 - BUILD["city"]["money"]
    g.cancel(pol, pol.construction, pol.construction[0])
    assert pol.money == 1000 and not pol.construction
    assert g.queue_build(pol, "city", p)
    pol.construction[0]["progress"] = BUILD["city"]["cost"]
    pol.daily(g)
    assert g.city[p] == 1 and g.vp[p] == vp0 + 2 and pol.money == 1000 - BUILD["city"]["money"]
    q = next(x for x, _ in W.nbrs[p] if x < W.n_land and g.owner[x] == pol.idx)
    money = pol.money
    assert g.queue_build(pol, "city", q)
    pol.construction[-1]["progress"] = BUILD["city"]["cost"]
    pol.construction = pol.construction[-1:]
    g.controller[q] = deu.idx
    pol.daily(g)
    assert pol.money == money and g.city[q] == 0 and not pol.construction
    g.controller[q] = pol.idx
    g.player = "POL"
    pol_div = g.by_owner["POL"][0]
    g.enterable("POL")
    hun = next(t for t in ("LTU", "LVA", "ROU", "CZE") if t in g.countries and g.countries[t].alive and not g.at_war("POL", t)
               and not g.allied("POL", t))
    tgt = next(x for x in range(W.n_land) if g.otag(x) == hun)
    g.declare_war("POL", hun)
    assert g.enterable("POL")[tgt], "кеш проходимости обновился после объявления войны"
    if not g.at_war("DEU", "POL"):
        g.declare_war("DEU", "POL")
    g.news.clear()
    mp = pol.manpower
    for k in range(MAX_CAP_MOVES):
        old = pol.capital
        g.controller[old] = deu.idx
        g.daily()
        assert pol.alive and pol.capital != old and pol.cap_moves == k + 1, "столица переехала"
    assert pol.manpower < mp and pol.bonus.get("civ_out", 0) < 0
    assert any(n["title"] == "Столица пала!" for n in g.news), "игроку пришла новость"
    g.controller[pol.capital] = deu.idx
    g.daily()
    assert not pol.alive, "третья потеря столицы — капитуляция"
    assert any("капитулирует" in n["title"] for n in g.news)
    g2 = Game(W, "ww2", seed=3)
    g2.player = "ITA"
    ev = next(e for e in g2.events if e[2] == "ITA")
    g2.events = [(0,) + tuple(ev[1:])]
    g2._events()
    assert g2.news and g2.news[0]["options"], "событие игрока — с выбором"
    g2.answer_news(None)
    assert not g2.news
    assert rank(0) == 0 and rank(400) == 3 and vet_mult(400) > vet_mult(50) > 1.0
    for _ in range(24 * 5):
        g2.step_hour()
    invariants(g2)


def test_trade_custom_tiles():
    from country import unit_price
    g = Game(W, "modern", seed=4)
    g.player = "POL"
    pol, ger = g.countries["POL"], g.countries["DEU"]
    g.rng.random = lambda: 0.0
    ger.money = 10_000
    ok, _ = g.sell_arms("POL", "DEU", "infantry", 2)
    assert ok and sum(1 for it in pol.production if it.get("buyer") == "DEU") == 2
    it = pol.production[0]
    it["progress"] = 10_000
    pol.money = max(pol.money, 1000)
    n_ger, m0, gm0, mp0 = len(g.by_owner.get("DEU", ())), pol.money, ger.money, ger.manpower
    pol.daily(g)
    g._recount()
    pay, cost = 2 * unit_price("infantry"), unit_price("infantry")
    assert pol.money == m0 + pay - cost and ger.money == gm0 - pay and len(g.by_owner["DEU"]) == n_ger + 1
    assert ger.manpower < mp0
    ger.money = 10
    assert not g.request("POL", "DEU", "money", 200)[0]
    ger.money = 5_000
    ok, _ = g.request("POL", "DEU", "money", 200)
    assert ok and ger.money == 4_800
    small = [p for p in range(W.n_land) if g.owner[p] == g.countries["RUS"].idx][:150]
    ch = [g.prov_chance("EST", "RUS", small[:k]) for k in (5, 40, 150)]
    assert ch[0] >= ch[1] >= ch[2] and all(0 <= c <= 0.95 for c in ch), ch
    tiles = [p for p, c in W.cities.items() if c.get("tile")]
    assert len(tiles) > 100 and all(W.px[p] < 60 for p in tiles)
    tag = g.add_country("Тестония", (10, 200, 10))
    provs = [p for p in range(W.n_land) if g.otag(p) == "LTU"]
    g.paint(provs, tag)
    g.finalize_custom()
    t = g.countries[tag]
    assert t.alive and not g.countries["LTU"].alive and g.owner[t.capital] == t.idx
    assert all(c.overlord != "LTU" for c in g.countries.values())
    assert g.by_owner.get(tag) and all(g.owner[d.prov] == g.countries[d.owner].idx
                                       for d in g.divisions.values() if d.prov < W.n_land)
    g.player = tag
    for _ in range(24 * 10):
        g.step_hour()
    invariants(g)


def test_strikes_plan_zone_factions():
    from country import unit_price
    from techs import TECHS
    g = Game(W, "modern", seed=8)
    g.player = "POL"
    pol = g.countries["POL"]
    assert any(pol.can_research(t) for t in TECHS) and not pol.has_unit("fpv") and "mis4" not in pol.techs
    pol.money = 100
    item = {"utype": "infantry", "progress": 0.0}
    assert g.order(pol, pol.production, item, unit_price("infantry")) and pol.money == 100 - unit_price("infantry")
    g.cancel(pol, pol.production, item)
    assert pol.money == 100
    g.declare_war("POL", "BLR")
    pol.techs |= {"mis1", "drn1", "drn2"}
    pol.recompute_bonus()
    pol.money = 1000
    n = W.n_land
    blr = g.countries["BLR"].idx
    near = next(p for p in range(n) if g.controller[p] == blr and g.strike_reach(pol, p))
    far = next(p for p in range(n) if g.controller[p] == blr and not g.strike_reach(pol, p))
    d = next(g.divisions[i] for p in range(n) if g.controller[p] == blr for i in g.prov_units.get(p, ()))
    hp0 = d.hp
    assert not g.strike("POL", "missile", d.prov)[0]
    pol.money = 5000
    assert g.queue_build(pol, "silo", pol.capital) and not g.queue_build(pol, "silo", pol.capital)
    pol.construction[-1]["progress"] = 10 ** 6
    pol.construction = pol.construction[-1:]
    pol.daily(g)
    assert g.silo[pol.capital] == 1 and g.silos(pol) == [pol.capital]
    pol.money = 1000
    assert g.in_range(pol, pol.capital, d.prov)
    assert g.strike("POL", "missile", d.prov, base=pol.capital)[0] and (d.hp < hp0 or d.id not in g.divisions)
    assert pol.money == 1000 - 300 and len(g.strikes) == 1
    assert not g.strike("POL", "missile", d.prov)[0], "перезарядка до завтра"
    assert not g.strike("POL", "fpv", far)[0] and g.strike("POL", "fpv", near)[0]
    assert g.strike("POL", "fpv", near)[0] and g.strike("POL", "fpv", near)[0] and not g.strike("POL", "fpv", near)[0]
    rus = g.countries["RUS"]
    assert not g.queue_build(rus, "silo", rus.capital) or rus.has_unit("missile")
    assert not g.strike("POL", "missile", pol.capital)[0], "по себе нельзя"
    x, y = float(W.cx[far]), float(W.cy[far])
    added = g.plan_zone([(x - 30, y - 30), (x + 30, y - 30), (x + 30, y + 30), (x - 30, y + 30)])
    assert added > 1 and far in g.plan["targets"]
    g2 = Game(W, "ww2", seed=8)
    g2.disband_factions()
    assert not g2.factions and all(c.faction is None for c in g2.countries.values())
    assert all(len(g2.enemies[t]) <= 3 for t in ("GBR", "FRA")), "без фракций нет мировой войны блоками"
    assert not g2.join_faction("ITA", "Ось") and g2.side("GBR") == g2.bloc("GBR")
    for _ in range(24 * 20):
        g2.step_hour()
    invariants(g2)


def test_call_allies_and_ai_peace():
    import ai
    g = Game(W, "modern", seed=5)
    g.player = "POL"
    g.declare_war("POL", "BLR", call_chance=0.0, att_chance=0.0)
    nato = [t for t in g.factions["НАТО"]["members"] if t != "POL"]
    assert not any(g.at_war(t, "BLR") for t in nato), "свои союзники сами не идут"
    g.rng.random = lambda: 0.0
    ok, _ = g.call_allies("POL", "BLR")
    helper = next(t for t in nato if g.at_war(t, "BLR"))
    assert ok and g.helpers[(helper, "BLR")] == "POL"
    assert not g.call_allies("POL", "BLR")[0], "повторно — только через 30 дней"
    p = next(p for p in range(W.n_land) if g.controller[p] == g.countries["BLR"].idx)
    g._capture(p, helper)
    assert g.ctag(p) == "POL", "трофеи союзника — игроку"
    g.war_score = lambda t: 0.5 if t == "BLR" else 1.0
    g.news.clear()
    ai.diplomacy(g)
    offer = next(n for n in g.news if n["options"] and n["options"][0][1][0] == "peace")
    g.news[:] = [offer]
    g.answer_news(offer["options"][0][1], offer)
    assert not g.at_war("POL", "BLR")


def test_render_headless():
    import pygame
    pygame.init()
    pygame.display.set_mode((800, 600))
    from render import MapRenderer
    g = Game(W, "ww2", seed=6)
    r = MapRenderer(W)
    r.attach(g)
    r.view_size = (800, 600)
    r.draw(pygame.display.get_surface(), g, selected=set(), player="DEU")
    g._capture(next(p for p in range(W.n_land) if g.owner[p] == g.countries["POL"].idx), "DEU") \
        if g.at_war("DEU", "POL") else None
    r.draw(pygame.display.get_surface(), g, selected=set(), player="DEU")
    pol = next(p for p in range(W.n_land) if g.owner[p] == g.countries["POL"].idx)
    r.zoom = 2.0
    r.center_on(float(W.cx[pol]), float(W.cy[pol]))
    g.captures.append((pol, next(q for q, _ in W.nbrs[pol] if q < W.n_land)))
    g.dirty.add(pol)
    r.update()
    assert pol in r.flows
    r.draw(pygame.display.get_surface(), g)
    r.flows[pol] = r.flows[pol][:5] + (-10.0,)
    r.draw(pygame.display.get_surface(), g)
    assert pol not in r.flows


def test_net_lan():
    import threading
    import generals
    import net
    from techs import TECHS
    g = Game(W, "ww2", seed=3)
    g.player = "DEU"
    srv = net.Server("test")
    stop = threading.Event()

    def pump():
        while not stop.is_set():
            srv.tick(g, True, 2)
            time.sleep(0.02)
    try:
        threading.Thread(target=pump, daemon=True).start()
        cl = net.Client("127.0.0.1", net.GAME_PORT)
        snap = net.load_snapshot(cl.first)
        assert snap.player == "DEU" and len(snap.owner) == W.n_land
        stop.set()
        time.sleep(0.1)
        cl.join("FRA")
        snap.world, snap.player = W, "FRA"
        fra = snap.countries["FRA"]
        d = next(x for x in snap.divisions.values() if x.owner == "FRA" and x.prov < W.n_land)
        target = next(p for p in range(W.n_land) if snap.owner[p] == fra.idx and p != d.prov and not snap.prov_units[p])
        money = g.countries["FRA"].money
        cl.call(snap.order_move, ([d.id], target), {}, snap)
        cl.call(snap.order, (fra, fra.production, {"utype": "inf", "progress": 0.0}, 10), {}, snap)
        cl.call(fra.start_research, (next(t for t in TECHS if fra.can_research(t)),), {}, snap)
        cl.call(generals.hire, (snap, fra), {}, snap)
        cl.call(snap.cancel, (fra, fra.production, {"utype": "inf", "progress": 0.0, "paid": 10}), {}, snap)
        deadline = time.time() + 3
        while time.time() < deadline and (not g.divisions[d.id].path or not g.countries["FRA"].research):
            srv.tick(g, True, 2)
            time.sleep(0.02)
        assert g.humans == {"FRA"}
        assert g.divisions[d.id].path, "приказ гостя не дошёл"
        assert g.countries["FRA"].research
        assert not g.countries["FRA"].production and g.countries["FRA"].money <= money, "отмена заказа не дошла"
        net.apply_call(g, b'{"t": ["g"], "f": "save", "a": [], "k": {}}')
        try:
            net.SafeUnpickler(net.io.BytesIO(net.pickle.dumps(os.system))).load()
            assert False, "небезопасный снимок распакован"
        except net.pickle.UnpicklingError:
            pass
        cl.close()
        deadline = time.time() + 3
        while time.time() < deadline and g.humans:
            srv.tick(g, True, 2)
            time.sleep(0.02)
        assert not g.humans, "ушедший гость остался человеком"
    finally:
        stop.set()
        srv.close()


def test_human_offers_and_guest_fog():
    g = Game(W, "ww2", seed=5)
    g.player, g.humans = "FRA", frozenset({"RUS"})
    fra, sov = g.countries["FRA"], g.countries["RUS"]
    sov.money, fra.money = 1000.0, 0.0
    ok, _ = g.request("FRA", "RUS", "money", 300)
    assert ok and fra.money == 0 and len(g.offers) == 1, "живому игроку решает бот"
    assert not g.request("FRA", "RUS", "money", 300)[0], "дубль предложения"
    assert g.inbox["RUS"], "гость не получил уведомление"
    assert not g.answer_offer("FRA", g.offers[0]["id"], True)[0], "ответил не тот игрок"
    assert g.answer_offer("RUS", g.offers[0]["id"], True)[0]
    assert fra.money == 300 and sov.money == 700 and not g.offers
    n_sov = len(g.by_owner["RUS"])
    assert g.gift("RUS", "FRA", "div", 2)[0]
    assert len(g.by_owner["RUS"]) == n_sov - 2
    g.request("RUS", "FRA", "mp", 10)
    g.answer_offer("FRA", g.offers[0]["id"], False)
    assert not g.offers and fra.manpower >= 10
    assert g.propose_alliance("FRA", "RUS")[0] and not g.allied("FRA", "RUS")
    g.answer_offer("RUS", g.offers[-1]["id"], True)
    assert g.allied("FRA", "RUS")
    g.difficulty = "hardcore"
    g.player, g.humans = "RUS", frozenset({"FRA"})
    g.__dict__.pop("_friends_hour", None)
    g._vis_hour = -1
    vis = g.visible()
    assert all(vis[d.prov] for d in g.by_owner["RUS"]), "гость не видит свои дивизии"


def test_stack_front_guest_plan():
    import numpy as np
    import net
    g = Game(W, "ww2", seed=7)
    g.player, g.humans, g.auto_front = "DEU", frozenset({"FRA"}), False
    deu = g.countries["DEU"]
    ids = [d.id for d in g.by_owner["DEU"] if d.prov < W.n_land][:6]
    goal = deu.capital
    assert g.order_move(ids, goal) == len(ids)
    for _ in range(24 * 30):
        g.step_hour()
        if all(g.divisions[i].prov == goal for i in ids if i in g.divisions):
            break
    assert sum(1 for i in g.prov_units[goal] if g.divisions[i].owner == "DEU") >= 2, "дивизии не встали стеком"
    if not g.at_war("DEU", "POL"):
        g.declare_war("DEU", "POL")
    all_ids = [d.id for d in g.by_owner["DEU"] if d.prov < W.n_land][:20]
    assert g.order_front(all_ids, "POL") > 0, "фронт не построен"
    pol = g.countries["POL"].idx
    ends = {g.divisions[i].path[-1] for i in all_ids if g.divisions[i].path}
    assert len(ends) > 3 and all(any(g.controller[q] == pol for q, _ in W.nbrs[p] if q < W.n_land) for p in ends)
    fra = g.countries["FRA"]
    fids = [d.id for d in g.by_owner["FRA"]][:5]
    target = [np.int64(p) for p in range(W.n_land) if g.controller[p] == g.countries["DEU"].idx][:3]
    tgt = [p.item() for p in target]
    snap = g
    for fn, args in ((g.plan_add, (target, None, "FRA")), (g.plan_set_divs, (fids, "FRA")),
                     (g.plan_control, ("FRA", "start"))):
        net.apply_call(g, net.encode_call(fn, args, {}, snap), "FRA")
    assert g.plan_of("FRA")["targets"] == set(tgt) and g.plan_of("FRA")["active"]
    assert not g.plan["targets"], "план гостя попал в план хоста"
    g.declare_war("FRA", "DEU")
    g._run_plan()
    assert any(g.divisions[i].path for i in fids if i in g.divisions), "план гостя не двинул дивизии"


def test_captured_land_stays_after_peace():
    g = Game(W, "ww2", seed=9)
    g.player = "DEU"
    deu, pol = g.countries["DEU"], g.countries["POL"]
    if not g.at_war("DEU", "POL"):
        g.declare_war("DEU", "POL")
    p = next(q for q in range(W.n_land) if g.owner[q] == pol.idx and q != pol.capital)
    g._capture(p, "DEU")
    assert g.controller[p] == deu.idx and g.owner[p] == pol.idx
    g.make_peace("DEU", "POL")
    assert g.owner[p] == deu.idx and g.controller[p] == deu.idx, "захваченное вернулось при мире"
    assert g.owner[pol.capital] == pol.idx


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t = time.time()
            fn()
            print(f"OK {name} ({time.time() - t:.1f} с)")
    print("Все проверки пройдены")
