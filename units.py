"""Типы дивизий и кораблей, сами дивизии и флоты."""

LAND = {
    "infantry": dict(name="Пехотная", short="ПЕХ", cost=80, mp=10, sa=12, ha=2, df=22, armor=0, pierce=4,
                     hard=0.0, hp=100, org=60, speed=4.0, boost=["inf"]),
    "artillery": dict(name="Артиллерийская", short="АРТ", cost=120, mp=8, sa=26, ha=5, df=12, armor=0, pierce=8,
                      hard=0.0, hp=80, org=40, speed=4.0, boost=["art"]),
    "anti_tank": dict(name="Противотанковая", short="ПТ", cost=130, mp=8, sa=8, ha=22, df=18, armor=0, pierce=40,
                      hard=0.1, hp=90, org=50, speed=4.0, boost=["at"]),
    "motorized": dict(name="Моторизованная", short="МОТ", cost=150, mp=10, sa=13, ha=3, df=20, armor=2, pierce=6,
                      hard=0.15, hp=100, org=60, speed=9.0, boost=["inf"]),
    "mechanized": dict(name="Механизированная", short="МЕХ", cost=220, mp=10, sa=16, ha=9, df=28, armor=12,
                       pierce=18, hard=0.5, hp=110, org=60, speed=9.0, boost=["inf", "mech"]),
    "tank": dict(name="Танковая", short="ТАНК", cost=300, mp=6, sa=22, ha=18, df=12, armor=25, pierce=25,
                 hard=0.85, hp=90, org=50, speed=7.0, boost=["armor"]),
}

NAVAL = {
    "destroyer": dict(name="Эсминец", cost=250, atk=6, hp=30, speed=32),
    "cruiser": dict(name="Крейсер", cost=500, atk=14, hp=70, speed=28),
    "battleship": dict(name="Линкор", cost=1400, atk=34, hp=200, speed=22),
    "submarine": dict(name="Подлодка", cost=200, atk=10, hp=20, speed=16),
    "carrier": dict(name="Авианосец", cost=1600, atk=40, hp=150, speed=26),
}
SHIP_ORDER = ["battleship", "carrier", "cruiser", "destroyer", "submarine"]

STRIKE = {
    "missile": dict(name="Ракетный удар", short="Ракета", price=300, dmg=30, org=25, bonus="missile"),
    "fpv": dict(name="Удар FPV-дронов", short="FPV-дроны", price=20, dmg=12, org=30, bonus="drone"),
}

UNIT_INFO = {
    "infantry": ("Солдаты с винтовками. Хорошо держат оборону и дёшевы.", "inf1"),
    "artillery": ("Пушки стреляют издалека и сильно бьют по пехоте.", "art1"),
    "anti_tank": ("Противотанковые пушки — лучшее средство против танков.", "at3"),
    "motorized": ("Пехота на грузовиках — быстро едет к фронту.", "mot1"),
    "mechanized": ("Солдаты в бронемашинах: быстрые и защищённые.", "mech1"),
    "tank": ("Танки прорывают фронт и громят пехоту. Боятся ПТ-пушек.", "tank3"),
    "destroyer": ("Быстрый корабль-охотник за подлодками.", "dd1"),
    "cruiser": ("Средний корабль с хорошими пушками.", "nav2"),
    "battleship": ("Огромный линкор — главная сила флота.", "bb1"),
    "submarine": ("Подлодка тайно топит вражеские корабли.", "ss1"),
    "carrier": ("Авианосец — самолёты бьют врага издалека.", "cv1"),
}


def land_stats(utype, bonus):
    u = LAND[utype]
    m = 1 + sum(bonus.get(b, 0) for b in u["boost"])
    armor_m = 1 + (bonus.get("armor", 0) if utype in ("tank", "mechanized") else 0)
    pierce_m = 1 + bonus.get("at", 0) * (utype == "anti_tank") + bonus.get("armor", 0) * (utype == "tank") \
        + (m - 1) * 0.5 * (utype not in ("anti_tank", "tank"))
    return {
        "sa": u["sa"] * m * (1 + bonus.get("att", 0)),
        "ha": u["ha"] * m * (1 + bonus.get("att", 0)),
        "df": u["df"] * m * (1 + bonus.get("def", 0)),
        "armor": u["armor"] * armor_m,
        "pierce": u["pierce"] * pierce_m,
        "hard": u["hard"],
        "hp": u["hp"],
        "org": u["org"] + bonus.get("org", 0),
        "speed": u["speed"] * (1 + bonus.get("speed", 0)),
    }


def ship_stats(stype, bonus):
    s = NAVAL[stype]
    b = bonus.get("sub", 0) if stype == "submarine" else bonus.get("naval", 0)
    return {"atk": s["atk"] * (1 + b), "hp": s["hp"] * (1 + b * 0.5), "speed": s["speed"]}


RANKS = [(0, "Новобранцы", 0.0), (48, "Обстрелянные", 0.08), (144, "Ветераны", 0.16), (336, "Элита", 0.25)]


def rank(xp):
    """Номер звания 0–3."""
    return sum(1 for need, _, _ in RANKS[1:] if xp >= need)


def vet_mult(xp):
    return 1 + RANKS[rank(xp)][2]


class Division:
    __slots__ = ("id", "owner", "utype", "prov", "hp", "org", "path", "progress", "leg", "attacking", "from_sea", "general", "xp")

    def __init__(self, did, owner, utype, prov, hp, org):
        self.id = did
        self.owner = owner
        self.utype = utype
        self.prov = prov
        self.hp = hp
        self.org = org
        self.path = []
        self.progress = 0.0
        self.leg = 0.0
        self.attacking = None
        self.from_sea = False
        self.general = None
        self.xp = 0.0

    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__}

    def __setstate__(self, st):
        self.general = None
        self.xp = 0.0
        for k, v in st.items():
            setattr(self, k, v)


class Ship:
    __slots__ = ("stype", "hp")

    def __init__(self, stype, hp):
        self.stype = stype
        self.hp = hp

    def __getstate__(self):
        return (self.stype, self.hp)

    def __setstate__(self, st):
        self.stype, self.hp = st


class Fleet:
    def __init__(self, fid, owner, zone, ships):
        self.id = fid
        self.owner = owner
        self.zone = zone
        self.ships = ships
        self.path = []
        self.progress = 0.0
        self.leg = 0.0
        self.home = zone
