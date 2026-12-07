"""Формирование наций: захватите нужные земли — и страна станет империей (новое имя, бонусы, земли — ваши)."""
import numpy as np

FORMABLES = {
    "rome": ("Римская империя", {"ITA", "GRC"}, ["ITA", "GRC", "ALB", "TUN", "LBY"],
             {"att": 0.1, "def": 0.1}, "Верните величие Рима: Италия, Греция и берега Африки"),
    "german_empire": ("Германская империя", {"DEU", "AUT"}, ["DEU", "AUT", "CZE", "LUX"],
                      {"att": 0.1, "mil_out": 0.1}, "Объедините все немецкие земли"),
    "russian_empire": ("Российская империя", {"RUS"}, ["RUS", "UKR", "BLR", "KAZ", "FIN", "POL", "LTU", "LVA", "EST"],
                       {"def": 0.1, "org": 5}, "Империя от Балтики до Тихого океана"),
    "europe": ("Европейская федерация", {"FRA", "DEU", "ITA", "ESP", "BEL", "NLD"},
               ["FRA", "DEU", "ITA", "ESP", "BEL", "NLD", "LUX", "AUT", "PRT"],
               {"civ_out": 0.15, "research": 0.1}, "Вся Западная Европа под одним флагом"),
    "scandinavia": ("Скандинавия", {"SWE", "NOR", "DNK", "FIN", "ISL"}, ["SWE", "NOR", "DNK", "FIN"],
                    {"def": 0.1, "research": 0.1}, "Северные страны вместе"),
    "commonwealth": ("Речь Посполитая", {"POL", "LTU"}, ["POL", "LTU", "BLR", "LVA"],
                     {"att": 0.05, "def": 0.1}, "Возродите великое государство Польши и Литвы"),
    "ottoman": ("Османская империя", {"TUR"}, ["TUR", "SYR", "IRQ", "LBN", "JOR", "ISR", "PSX"],
                {"att": 0.05, "civ_out": 0.1}, "Ближний Восток снова под властью султана"),
    "yugoslavia": ("Великая Югославия", {"SRB", "HRV", "SVN", "BIH", "MNE", "MKD", "YUG"},
                   ["SRB", "HRV", "SVN", "BIH", "MNE", "MKD", "KOS"], {"def": 0.15}, "Все южные славяне в одной стране"),
    "arabia": ("Великая Аравия", {"SAU", "YEM", "OMN", "IRQ", "JOR"},
               ["SAU", "YEM", "OMN", "ARE", "QAT", "KWT", "JOR", "IRQ", "SYR"],
               {"civ_out": 0.15, "att": 0.05}, "Весь Аравийский полуостров и Месопотамия"),
    "colombia": ("Великая Колумбия", {"COL", "VEN", "ECU", "PAN"}, ["COL", "VEN", "ECU", "PAN"],
                 {"att": 0.05, "def": 0.05, "civ_out": 0.1}, "Мечта Боливара сбылась"),
    "korea": ("Объединённая Корея", {"KOR", "PRK"}, ["KOR", "PRK"], {"research": 0.15}, "Север и Юг снова вместе"),
}
NEED = 0.9


def _ne(world):
    """Тег страны карты (Natural Earth) для каждой провинции суши."""
    ne = getattr(world, "_ne_tags", None)
    if ne is None:
        tags = np.array([c["tag"] for c in world.countries])
        ne = world._ne_tags = tags[world.prov_country[:world.n_land]]
    return ne


def region(game, fid):
    cache = game.__dict__.setdefault("_form_regions", {})
    if fid not in cache:
        cache[fid] = np.nonzero(np.isin(_ne(game.world), FORMABLES[fid][2]))[0]
    return cache[fid]


def formed(game):
    return game.__dict__.setdefault("formed", {})


def available(game, tag):
    """Что может сформировать страна (ещё не сформировано никем)."""
    done = formed(game)
    return [f for f, v in FORMABLES.items() if tag in v[1] and f not in done]


def progress(game, tag, fid):
    provs = region(game, fid)
    if len(provs) == 0:
        return 0.0
    return float((game.controller[provs] == game.countries[tag].idx).mean())


def can_form(game, tag, fid):
    c = game.countries[tag]
    return fid in available(game, tag) and c.alive and not c.overlord and progress(game, tag, fid) >= NEED


def form(game, tag, fid):
    if not can_form(game, tag, fid):
        return False, "Пока нельзя: нужно больше земель"
    name, _, _, eff, _ = FORMABLES[fid]
    c = game.countries[tag]
    old = c.name
    provs = region(game, fid)
    mine = provs[game.controller[provs] == c.idx]
    game.owner[mine] = c.idx
    game.core[mine] = True
    c.name = name
    sp_name, sp_eff = c.spirit if c.spirit else (None, {})
    merged = dict(sp_eff)
    for k, v in eff.items():
        merged[k] = merged.get(k, 0) + v
    c.spirit = (f"{sp_name} · {name}" if sp_name else name, merged)
    c.recompute_bonus()
    formed(game)[fid] = tag
    game.dirty.update(mine.tolist())
    game._recount()
    game.notify(None, f"{old} провозглашает: {name}!", (255, 204, 64))
    game.add_news(f"Рождение державы: {name}", f"{old} провозглашает: {name}! {FORMABLES[fid][4]}.", tag)
    return True, f"Вы сформировали: {name}!"


def daily(game):
    """Раз в месяц: ИИ формирует нации, игроку подсказываем, когда можно."""
    if game.date.day != 1:
        return
    for c in game.countries.values():
        if not c.alive:
            continue
        for fid in available(game, c.tag):
            if not can_form(game, c.tag, fid):
                continue
            if c.tag == game.player:
                game.notify(c.tag, f"Можно сформировать «{FORMABLES[fid][0]}»! Вкладка «Нации» (J)", (255, 204, 64))
            else:
                form(game, c.tag, fid)
