"""Генералы: командуют группой дивизий и дают им бонусы. С опытом растёт уровень (1–5)."""

TRAITS = {
    "attack": ("Мастер наступления", "+20% к атаке"),
    "defense": ("Стальная оборона", "+20% к защите"),
    "armor": ("Танкист", "танки и мех.: +25% атаки, +15% скорости"),
    "mountain": ("Горный стрелок", "горы и холмы не мешают атаке"),
    "speed": ("Стремительный", "+20% скорости марша"),
}
TRAIT_ORDER = ["attack", "defense", "armor", "mountain", "speed"]
ARMORED = ("tank", "mechanized", "motorized")
MAX_DIVS = 24
MAX_GENERALS = 10
HIRE_MP = 25
XP_PER_LEVEL = 120
LEARN_AT = (3, 5)

NAMES = {
    "ww1": {
        "DEU": ["Гинденбург", "Людендорф", "Макензен", "Фалькенхайн"],
        "AUT": ["Конрад", "Бороевич", "Пфланцер-Балтин"],
        "TUR": ["Мустафа Кемаль", "Энвер-паша", "Джемаль-паша"],
        "FRA": ["Жоффр", "Фош", "Петен", "Нивель"],
        "GBR": ["Хейг", "Френч", "Алленби", "Плумер"],
        "RUS": ["Брусилов", "Алексеев", "Корнилов", "Юденич"],
        "ITA": ["Кадорна", "Диас", "Капелло"],
        "USA": ["Першинг", "Лиджен", "Буллард"],
        "JPN": ["Камио", "Акияма", "Осима"],
    },
    "ww2": {
        "DEU": ["Манштейн", "Гудериан", "Роммель", "Модель"],
        "ITA": ["Мессе", "Грациани", "Кавальеро"],
        "JPN": ["Ямасита", "Хомма", "Имамура", "Курибаяси"],
        "GBR": ["Монтгомери", "Слим", "Александер", "Уэйвелл"],
        "FRA": ["Жуэн", "Вейган", "де Голль", "Жиро"],
        "RUS": ["Жуков", "Рокоссовский", "Конев", "Василевский"],
        "USA": ["Эйзенхауэр", "Паттон", "Брэдли", "Макартур"],
        "CHN": ["Бай Чунси", "Сюэ Юэ", "Ли Цзунжэнь"],
        "POL": ["Андерс", "Кутшеба", "Рыдз-Смиглы"],
    },
}
CALLSIGNS = ["Гром", "Сокол", "Буря", "Беркут", "Барс", "Ястреб", "Тайфун", "Волк", "Медведь", "Орёл", "Кремень",
             "Шторм", "Рысь", "Зубр", "Вихрь", "Скала"]


def _name(game, c, k):
    pool = NAMES.get(game.mode, {}).get(c.tag, [])
    if k < len(pool):
        return pool[k]
    return f"Генерал «{CALLSIGNS[(k + c.idx) % len(CALLSIGNS)]}»"


def _new(game, c, skill):
    k = sum(1 for g in game.generals.values() if g["owner"] == c.tag)
    gid = game.next_id
    game.next_id += 1
    game.generals[gid] = {"id": gid, "owner": c.tag, "name": _name(game, c, k),
                          "trait": TRAIT_ORDER[(k + c.idx) % len(TRAIT_ORDER)], "skill": skill, "xp": 0}
    return game.generals[gid]


def make(game):
    """Стартовые генералы: у великих держав 4, у крупных армий 2, у остальных 1."""
    majors = set(game.sc["majors"])
    for c in game.countries.values():
        n_div = len(game.by_owner.get(c.tag, ()))
        if not c.alive or n_div == 0:
            continue
        k = 4 if c.tag in majors else 2 if n_div >= 10 else 1
        for i in range(k):
            _new(game, c, 3 if (c.tag in majors and i == 0) else 2 if c.tag in majors else 1)
        auto_assign(game, c)


def of_country(game, tag):
    return [g for g in game.generals.values() if g["owner"] == tag]


def count(game, gid):
    return sum(1 for d in game.divisions.values() if d.general == gid)


def hire(game, c):
    if len(of_country(game, c.tag)) >= MAX_GENERALS:
        return False, f"Не больше {MAX_GENERALS} генералов"
    if c.manpower < HIRE_MP:
        return False, "Мало людей"
    c.manpower -= HIRE_MP
    g = _new(game, c, 1)
    return True, f"Новый генерал: {g['name']} ({TRAITS[g['trait']][0]})"


def assign(game, gid, div_ids):
    """Отдать дивизии генералу (сколько влезет). Возвращает число назначенных."""
    g = game.generals.get(gid)
    if not g:
        return 0
    free = MAX_DIVS - count(game, gid)
    n = 0
    for i in div_ids:
        d = game.divisions.get(i)
        if d is None or d.owner != g["owner"] or d.general == gid:
            continue
        if n >= free:
            break
        d.general = gid
        n += 1
    return n


def release(game, gid):
    for d in game.divisions.values():
        if d.general == gid:
            d.general = None


def auto_assign(game, c):
    """ИИ: генералы забирают дивизии без командира."""
    gens = of_country(game, c.tag)
    if not gens:
        return
    free = [d.id for d in game.by_owner.get(c.tag, ()) if d.general is None and d.id in game.divisions]
    for g in gens:
        if not free:
            break
        n = assign(game, g["id"], free)
        free = free[n:]


def get(game, d):
    gid = d.general
    return game.generals.get(gid) if gid is not None else None


def traits(g):
    """Главное умение + выученные на 3-м и 5-м уровне."""
    return [g["trait"]] + g.get("extra", [])


def att_mult(g, utype):
    if not g:
        return 1.0
    t = traits(g)
    m = 1 + 0.04 * g["skill"]
    if "attack" in t:
        m += 0.2
    if "armor" in t and utype in ARMORED:
        m += 0.25
    return m


def def_mult(g):
    if not g:
        return 1.0
    return 1 + 0.04 * g["skill"] + (0.2 if "defense" in traits(g) else 0)


def speed_mult(g, utype):
    if not g:
        return 1.0
    t = traits(g)
    m = 1.2 if "speed" in t else 1.0
    return m * (1.15 if "armor" in t and utype in ARMORED else 1.0)


def gain_xp(game, g):
    g["xp"] += 1
    if g["skill"] < 5 and g["xp"] >= XP_PER_LEVEL * g["skill"]:
        g["xp"] = 0
        g["skill"] += 1
        learned = ""
        if g["skill"] in LEARN_AT:
            new = next(t for t in TRAIT_ORDER[TRAIT_ORDER.index(g["trait"]) + 1:] + TRAIT_ORDER if t not in traits(g))
            g.setdefault("extra", []).append(new)
            learned = f" Новое умение: {TRAITS[new][0]}"
        if g["owner"] == game.player:
            game.notify(g["owner"], f"{g['name']} получил опыт: уровень {g['skill']}!{learned}", (255, 204, 64))
