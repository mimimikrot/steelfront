from techs import TECHS, research_days
from units import LAND, NAVAL, land_stats, ship_stats

BUILD = {
    "civ": dict(name="Гражданская фабрика", cost=1000, money=300, desc="Ускоряет строительство и даёт +1 $ в день"),
    "mil": dict(name="Военный завод", cost=800, money=240, desc="Производит дивизии"),
    "dock": dict(name="Верфь", cost=700, money=200, desc="Строит корабли (только побережье)"),
    "fort": dict(name="Укрепления", cost=300, money=100, desc="+12% защиты за уровень (до 5)"),
    "city": dict(name="Город", cost=600, money=400,
                 desc="+4 $ и +0.3 тыс. людей в день, +2 победных очка за уровень (до 3). Враг захочет его взять!"),
    "silo": dict(name="Ракетная база", cost=700, money=800,
                 desc="Отсюда запускают ракеты: выберите базу на карте, потом цель. Одна ракета в день, "
                      "дальность ~2000 км. Нужна технология «Тактические ракеты»"),
}
CITY_MAX = 3
CITY_INCOME = 4.0
CITY_MP = 0.3
UPKEEP_DIV = 0.2
UPKEEP_SHIP = 0.25
MAX_CAP_MOVES = 2


def unit_price(utype):
    return LAND[utype]["cost"]


def ship_price(stype):
    return NAVAL[stype]["cost"] // 2
CIV_PER_PROJECT = 10
MIL_PER_LINE = 15
DOCK_PER_SHIP = 10
FORT_MAX = 5

UNLOCK = {}
for _t in TECHS.values():
    for _u in _t["unlock"]:
        UNLOCK[_u] = _t["id"]


class Country:
    overlord = None
    money = 0.0
    income = 0.0
    cap_moves = 0
    def __init__(self, tag, idx, name, color, major):
        self.tag = tag
        self.idx = idx
        self.name = name
        self.color = color
        self.major = major
        self.alive = True
        self.faction = None
        self.capital = -1
        self.techs = set()
        self.research = []
        self.slots = 4 if major else 2
        self.construction = []
        self.production = []
        self.shipyard = []
        self.manpower = 0.0
        self.mp_gain = 0.0
        self.civ = self.mil = self.dock = 0
        self.bonus = {}
        self.spirit = None
        self._stats = {}

    def recompute_bonus(self):
        b = dict(self.spirit[1]) if self.spirit else {}
        for tid in self.techs:
            for k, v in TECHS[tid]["eff"].items():
                b[k] = b.get(k, 0) + v
        if self.cap_moves:
            for k in ("civ_out", "mil_out"):
                b[k] = b.get(k, 0) - 0.15 * self.cap_moves
        self.bonus = b
        self._stats = {}

    def has_unit(self, utype):
        return UNLOCK.get(utype) in self.techs

    def unlocked_land(self):
        return [u for u in LAND if self.has_unit(u)]

    def unlocked_ships(self):
        return [s for s in NAVAL if self.has_unit(s)]

    def stats(self, utype):
        s = self._stats.get(utype)
        if s is None:
            s = self._stats[utype] = land_stats(utype, self.bonus)
        return s

    def sstats(self, stype):
        key = "ship:" + stype
        s = self._stats.get(key)
        if s is None:
            s = self._stats[key] = ship_stats(stype, self.bonus)
        return s

    def can_research(self, tid):
        t = TECHS[tid]
        return (tid not in self.techs and all(r[0] != tid for r in self.research)
                and (t["req"] is None or t["req"] in self.techs))

    def stop_research(self, tid):
        self.research = [r for r in self.research if r[0] != tid]

    def start_research(self, tid):
        if len(self.research) < self.slots and self.can_research(tid):
            self.research.append([tid, 0.0])
            return True
        return False

    def daily(self, game):
        year = game.date.year
        b = self.bonus
        avail = self.civ
        for item in list(self.construction):
            if avail <= 0:
                break
            bd = BUILD[item["kind"]]
            if item["progress"] >= bd["cost"] and "paid" not in item and self.money < bd["money"]:
                continue
            use = min(CIV_PER_PROJECT, avail)
            avail -= use
            item["progress"] = min(bd["cost"], item["progress"] + use * max(0.1, 1 + b.get("civ_out", 0)))
            if item["progress"] >= bd["cost"] and ("paid" in item or self.money >= bd["money"]):
                if game.finish_building(self, item):
                    self.construction.remove(item)

        avail = self.mil
        for item in list(self.production):
            if avail <= 0:
                break
            cost = LAND[item["utype"]]["cost"]
            if item.get("buyer") and item["progress"] >= cost:
                if game.deliver_arms(self, item):
                    self.production.remove(item)
                continue
            price = 0 if "paid" in item else unit_price(item["utype"])
            if item["progress"] >= cost and (self.money < price or self.manpower < LAND[item["utype"]]["mp"]):
                continue
            use = min(MIL_PER_LINE, avail)
            avail -= use
            item["progress"] = min(cost, item["progress"] + use * max(0.1, 1 + b.get("mil_out", 0)))
            if item["progress"] >= cost and not item.get("buyer") and self.manpower >= LAND[item["utype"]]["mp"] and self.money >= price:
                if game.spawn_division(self, item["utype"]):
                    self.manpower -= LAND[item["utype"]]["mp"]
                    self.money -= price
                    self.production.remove(item)

        avail = self.dock
        for item in list(self.shipyard):
            if avail <= 0:
                break
            cost = NAVAL[item["stype"]]["cost"]
            price = 0 if "paid" in item else ship_price(item["stype"])
            if item["progress"] >= cost and self.money < price:
                continue
            use = min(DOCK_PER_SHIP, avail)
            avail -= use
            item["progress"] = min(cost, item["progress"] + use * (1 + b.get("dock_out", 0)))
            if item["progress"] >= cost and self.money >= price and game.spawn_ship(self, item["stype"]):
                self.money -= price
                self.shipyard.remove(item)

        for r in list(self.research):
            r[1] += 1
            if r[1] >= research_days(TECHS[r[0]], year, b.get("research", 0)):
                self.research.remove(r)
                self.techs.add(r[0])
                self.recompute_bonus()
                game.notify(self.tag, f"Исследовано: {TECHS[r[0]]['name']}", (130, 200, 255))
                b = self.bonus

        self.manpower += self.mp_gain
