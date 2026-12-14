import math
import random
import threading
import time
import traceback
from collections import deque

import numpy as np
import pygame
from scipy.spatial import cKDTree

import audio
import formables
import generals
import mapgen
import net
import ui
from country import (BUILD, CITY_MAX, CIV_PER_PROJECT, DOCK_PER_SHIP, MAX_CAP_MOVES, MIL_PER_LINE, UNLOCK, UPKEEP_DIV,
                     ship_price, unit_price)
from game import DIFFICULTY, Game, save_exists, tag_color
from scenarios import SCENARIOS
from settings import (C_BAD, C_BG, C_BLUE, C_BORDER, C_DIM, C_GOLD, C_GOOD, C_GREEN, C_PANEL2, C_RED, C_TEXT,
                      GFX, MIN_RES, SCREEN_H, SCREEN_W, SPEEDS, TITLE, save_gfx)
from techs import BY_CAT, CATEGORIES, DESC, TECHS, research_days
from units import LAND, NAVAL, RANKS, SHIP_ORDER, STRIKE, UNIT_INFO, rank
from worldmap import TERRAIN

MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря"]
EFF = {"missile": "Сила ракет", "drone": "Сила дронов", "ew": "Защита от дронов", "inf": "Пехота", "art": "Артиллерия", "at": "Противотанковые", "armor": "Танки", "mech": "Мех. дивизии",
       "naval": "Надводный флот", "sub": "Подлодки", "mil_out": "Выпуск военных заводов",
       "civ_out": "Скорость строительства", "dock_out": "Выпуск верфей", "research": "Скорость исследований",
       "att": "Атака всех дивизий", "def": "Защита всех дивизий", "org": "Организация", "speed": "Скорость"}


def fmt_date(d):
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def fmt_people(k):
    return f"{k / 1000:.1f} млн" if k >= 1000 else f"{int(k)} тыс."


def map_xy(lon, lat):
    x, y = mapgen.project(lon, lat)
    return float(x), float(y)


class Screen:
    def __init__(self, app):
        self.app = app

    def handle(self, e):
        pass

    def update(self, dt):
        pass

    def draw(self, s):
        pass


class LoadingScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.text, self.frac, self.done, self.err = "Загрузка…", 0.0, False, None
        threading.Thread(target=self._work, daemon=True).start()

    def _prog(self, text, frac):
        self.text, self.frac = text, frac

    def _work(self):
        try:
            if not mapgen.cache_ok():
                mapgen.build(lambda t, f: self._prog("Первый запуск: " + t, f * 0.8))
            self._prog("Загружаю карту…", 0.85)
            from worldmap import WorldMap
            world = WorldMap()
            self._prog("Рисую рельеф и моря…", 0.92)
            from render import MapRenderer
            r = MapRenderer(world)
            r.view_size = (SCREEN_W, SCREEN_H)
            r.attach(None)
            self.app.world, self.app.renderer = world, r
            self.done = True
        except Exception:
            self.err = traceback.format_exc()

    def update(self, dt):
        if self.done:
            self.app.go(MainMenu(self.app))

    def draw(self, s):
        s.fill((0, 0, 0))
        logo = ui.image("logo.png", (800, 279), alpha=True)
        if logo:
            s.blit(logo, logo.get_rect(center=(SCREEN_W // 2, SCREEN_H // 2 - 150)))
        else:
            ui.draw_text(s, TITLE, (SCREEN_W // 2, SCREEN_H // 2 - 80), 56, C_GOLD, bold=True, anchor="center")
        r = pygame.Rect(SCREEN_W // 2 - 300, SCREEN_H // 2 + 60, 600, 22)
        ui.bar(s, r, self.frac, C_GOLD, bg=(40, 44, 60))
        pygame.draw.rect(s, C_BORDER, r, 2, border_radius=6)
        ui.draw_text(s, self.text, (SCREEN_W // 2, SCREEN_H // 2 + 104), 18, C_TEXT, anchor="center")
        if self.err:
            for i, line in enumerate(self.err.splitlines()[-12:]):
                ui.draw_text(s, line, (40, 80 + i * 20), 14, C_BAD)


_OVERLAYS = {}


def dark_overlay(s, alpha=150, left=True):
    key = (s.get_size(), alpha, left)
    ov = _OVERLAYS.get(key)
    if ov is None:
        ov = _OVERLAYS[key] = pygame.Surface(s.get_size(), pygame.SRCALPHA)
        ov.fill((8, 10, 14, alpha))
        if left:
            g = pygame.Surface((620, SCREEN_H), pygame.SRCALPHA)
            for x in range(620):
                pygame.draw.line(g, (8, 10, 14, int(200 * (1 - x / 620))), (x, 0), (x, SCREEN_H))
            ov.blit(g, (0, 0))
    s.blit(ov, (0, 0))


class MainMenu(Screen):
    def __init__(self, app):
        super().__init__(app)
        if app.net:
            app.net.close()
            app.net = None
        if app.browser is None:
            app.browser = net.Browser()
        self.servers = []
        self.net_msg = ""
        r = app.renderer
        r.attach(None)
        r.zoom = r.min_zoom() * 1.7
        r.center_on(*map_xy(10, 35))
        self.buttons = []
        y = 400
        items = [("НОВАЯ ИГРА", lambda: app.go(ModeSelect(app)), C_GREEN)]
        if save_exists():
            items.append(("ПРОДОЛЖИТЬ", self._load, C_BLUE))
        items.append(("НАСТРОЙКИ", lambda: app.go(SettingsScreen(app, MainMenu(app))), (120, 96, 200)))
        items.append(("ВЫХОД", app.quit, C_RED))
        for text, cb, col in items:
            self.buttons.append(ui.Button((80, y, 380, 62), text, cb, size=24, bold=True, accent=col))
            y += 80
        audio.play_music("menu")

    def _load(self):
        g = Game.load(self.app.world)
        if g:
            self.app.go(GameScreen(self.app, g))
        else:
            self.buttons[1].text, self.buttons[1].enabled = "Сохранение от старой карты", False

    def handle(self, e):
        for b in self.buttons + self.servers:
            b.handle(e)

    def _join(self, addr):
        try:
            cl = net.Client(*addr)
            g = net.load_snapshot(cl.first)
        except Exception as ex:
            self.net_msg = f"Не удалось подключиться: {ex}"
            return
        g.world = self.app.world
        g.dirty_all = True
        g.captures, g.strikes = deque(maxlen=100), deque(maxlen=50)
        g.host_tag = g.player
        g.humans = frozenset(g.humans | {g.player})
        g.news = []
        self.app.net = cl
        self.app.go(CountrySelect(self.app, g.mode, game=g))

    def update(self, dt):
        r = self.app.renderer
        r.cam_x += dt * 14 / r.zoom
        if r.cam_x >= r.world.w - SCREEN_W / r.zoom - 1:
            r.cam_x = 0
        r.clamp()

    def draw(self, s):
        bg = ui.rounded_picture("custom/menu_bg.jpg", (SCREEN_W, SCREEN_H))
        if bg is not None:
            s.blit(bg, (0, 0))
        else:
            self.app.renderer.draw(s, None)
        dark_overlay(s, 60)
        logo = ui.image("logo.png", (640, 223), alpha=True)
        if logo:
            s.blit(logo, (60, 60))
        else:
            ui.draw_text(s, TITLE, (80, 150), 64, C_GOLD, bold=True, shadow=True)
        ui.draw_text(s, "Стратегия о мировых войнах  ·  1914  ·  1939  ·  2026", (84, 310), 22, C_GOLD, bold=True,
                     shadow=True)
        m = pygame.mouse.get_pos()
        for b in self.buttons:
            b.draw(s, m)
        self._server_list(s, m)
        if not audio.custom_tracks():
            ui.draw_text(s, "Музыка: положите свои .ogg/.mp3 в папку assets/music/custom", (84, SCREEN_H - 40), 15,
                         C_GOLD, shadow=True)
        ui.draw_text(s, "Карта: Natural Earth · флаги: flagcdn.com, Wikimedia Commons · фото: Википедия",
                     (SCREEN_W - 16, SCREEN_H - 12), 13, C_DIM, anchor="bottomright")


    def _server_list(self, s, m):
        x, y, w = SCREEN_W - 520, 400, 440
        ui.draw_text(s, "СЕРВЕРЫ В ЛОКАЛЬНОЙ СЕТИ", (x, y - 40), 20, C_GOLD, bold=True, shadow=True)
        found = self.app.browser.list() if self.app.browser.alive else []
        self.servers = []
        for i, (addr, info) in enumerate(found[:8]):
            era = SCENARIOS.get(info.get("mode"), {}).get("title", "")
            b = ui.Button((x, y + i * 70, w, 60), f"{info.get('name', addr[0])} · {era} · игроков: {info.get('players', 1)}",
                          lambda a=addr: self._join(a), size=17, bold=True, accent=C_BLUE)
            b.draw(s, m)
            self.servers.append(b)
        if not found:
            text = "Ищем... Друг должен начать игру с кнопкой «Онлайн: ВКЛ»" if self.app.browser.alive \
                else "Поиск серверов недоступен: порт занят"
            ui.draw_text(s, text, (x, y), 15, C_DIM, shadow=True)
        if self.net_msg:
            ui.draw_text(s, self.net_msg, (x, y + len(found[:8]) * 70 + 10), 15, C_BAD, shadow=True)


RES_LIST = [(1600, 900), (1920, 1080), (2048, 1152), (2560, 1440), (3200, 1800), (3840, 2160)]


def _onoff(v):
    return "ВКЛ" if v else "ВЫКЛ"


PRESETS = {
    "fast": ("Быстро", {"relief": False, "smooth": False, "effects": False, "labels": True, "cities": True}),
    "pretty": ("Красиво", {"relief": True, "smooth": True, "effects": True, "labels": True, "cities": True}),
}


def apply_preset(app, key):
    relief = GFX["relief"]
    GFX.update(PRESETS[key][1])
    if GFX["relief"] != relief:
        app.renderer.full_redraw()
    save_gfx()


def toggle_gfx(app, key):
    GFX[key] = not GFX[key]
    if key == "relief":
        app.renderer.full_redraw()
    save_gfx()


class SettingsScreen(Screen):

    def __init__(self, app, back):
        super().__init__(app)
        self.back_to = back
        try:
            dw, dh = pygame.display.get_desktop_sizes()[0]
        except (pygame.error, IndexError):
            dw, dh = 1920, 1080
        self.desktop = (max(dw, MIN_RES[0]), max(dh, MIN_RES[1]))
        self.res = sorted({r for r in RES_LIST if r[0] <= self.desktop[0] and r[1] <= self.desktop[1]}
                          | {self.desktop, tuple(GFX["res"])})
        self.rows = [
            ("Готовые настройки", lambda: "Быстро / Красиво", self._preset,
             "Быстро — для слабого компьютера, Красиво — всё включено"),
            ("Разрешение", self._res_text, self._next_res,
             "Чем больше — тем чётче, но мельче текст. Применится после перезапуска"),
            ("Полный экран (F11)", lambda: _onoff(GFX["fullscreen"]), self.app.toggle_fullscreen, ""),
            ("Рельеф суши", lambda: _onoff(GFX["relief"]), self._relief, "Неровная «земля» на карте"),
            ("Плавное увеличение карты", lambda: _onoff(GFX["smooth"]), self._flip("smooth"),
             "ВЫКЛ — быстрее на слабом компьютере, но пиксельно"),
            ("Названия стран", lambda: _onoff(GFX["labels"]), self._flip("labels"), ""),
            ("Города", lambda: _onoff(GFX["cities"]), self._flip("cities"), ""),
            ("Взрывы в боях", lambda: _onoff(GFX["effects"]), self._flip("effects"), ""),
            ("Кадров в секунду", lambda: str(GFX["fps"]), self._next_fps, "Меньше — тише вентилятор"),
            ("Громкость музыки", lambda: f"{GFX['music']}%", self._next_vol, ""),
            ("Звук кнопок", lambda: _onoff(GFX["sound"]), self._flip("sound"), ""),
        ]
        self.start_res = tuple(GFX["res"])
        self.done = ui.Button((0, 0, 300, 54), "Готово", self._close, size=20, bold=True, accent=C_GREEN)

    def _res_text(self):
        w, h = GFX["res"]
        tag = "  (как у экрана)" if (w, h) == self.desktop else ""
        return f"{w} x {h}{tag}"

    def _next_res(self):
        cur = tuple(GFX["res"])
        i = self.res.index(cur) if cur in self.res else -1
        GFX["res"] = list(self.res[(i + 1) % len(self.res)])

    def _relief(self):
        GFX["relief"] = not GFX["relief"]
        self.app.renderer.full_redraw()

    def _preset(self):
        apply_preset(self.app, "pretty" if not GFX["relief"] else "fast")

    def _flip(self, key):
        def f():
            GFX[key] = not GFX[key]
        return f

    def _next_fps(self):
        opts = [30, 60, 120, 144]
        GFX["fps"] = opts[(opts.index(GFX["fps"]) + 1) % len(opts)]

    def _next_vol(self):
        GFX["music"] = (GFX["music"] + 10) % 110
        audio.set_volume()

    def _close(self):
        save_gfx()
        if tuple(GFX["res"]) != self.start_res:
            self.app.restart()
        else:
            self.app.go(self.back_to)

    def _layout(self):
        w, rh = 900, 58
        x = (SCREEN_W - w) // 2
        y0 = max(120, (SCREEN_H - len(self.rows) * rh - 90) // 2)
        return x, y0, w, rh

    def handle(self, e):
        if e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
            self._close()
            return
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            x, y0, w, rh = self._layout()
            for i, row in enumerate(self.rows):
                if pygame.Rect(x + w - 330, y0 + i * rh + 6, 320, rh - 12).collidepoint(e.pos):
                    audio.click()
                    row[2]()
                    return
        self.done.handle(e)

    def draw(self, s):
        bg = ui.rounded_picture("custom/menu_bg.jpg", (SCREEN_W, SCREEN_H))
        if bg is not None:
            s.blit(bg, (0, 0))
        else:
            self.app.renderer.draw(s, None)
        dark_overlay(s, 170, left=False)
        x, y0, w, rh = self._layout()
        ui.draw_text(s, "НАСТРОЙКИ", (SCREEN_W // 2, y0 - 60), 44, C_GOLD, bold=True, anchor="center", shadow=True)
        ui.panel(s, (x - 20, y0 - 10, w + 40, len(self.rows) * rh + 20), alpha=235)
        m = pygame.mouse.get_pos()
        for i, (name, val, _, hint) in enumerate(self.rows):
            y = y0 + i * rh
            ui.draw_text(s, name, (x + 10, y + (10 if hint else 18)), 20, C_TEXT, bold=True)
            if hint:
                ui.draw_text(s, hint, (x + 10, y + 34), 13, C_DIM)
            b = ui.Button((x + w - 330, y + 6, 320, rh - 12), val(), size=17, bold=True)
            b.draw(s, m)
        self.done.rect.center = (SCREEN_W // 2, y0 + len(self.rows) * rh + 50)
        self.done.text = "Перезапустить и применить" if tuple(GFX["res"]) != self.start_res else "Готово"
        self.done.draw(s, m)


class ModeSelect(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.cards = []
        w, h, gap = 450, 470, 30
        x0 = (SCREEN_W - 3 * w - 2 * gap) // 2
        for i, key in enumerate(["ww1", "ww2", "modern"]):
            self.cards.append((key, pygame.Rect(x0 + i * (w + gap), 210, w, h)))
        self.back = ui.Button((40, SCREEN_H - 80, 200, 46), "Назад", lambda: app.go(MainMenu(app)), size=18)
        self.custom = ui.Button((x0, 210 + h + 30, 3 * w + 2 * gap, 60), "СВОЙ МИР — нарисуйте карту сами", 
                                lambda: app.go(CustomEditor(app)), size=22, bold=True, accent=(150, 96, 200))

    def handle(self, e):
        self.back.handle(e)
        if self.custom.handle(e):
            return
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            for key, r in self.cards:
                if r.collidepoint(e.pos):
                    self.app.go(CountrySelect(self.app, key))

    def draw(self, s):
        self.app.renderer.draw(s, None)
        dark_overlay(s, 175, left=False)
        ui.draw_text(s, "ВЫБЕРИТЕ ЭПОХУ", (SCREEN_W // 2, 120), 44, C_GOLD, bold=True, anchor="center", shadow=True)
        m = pygame.mouse.get_pos()
        pics = {"ww1": "tech/tank1.jpg", "ww2": "tech/tank3.jpg", "modern": "tech/tank7.jpg"}
        for key, r in self.cards:
            sc = SCENARIOS[key]
            hover = r.collidepoint(m)
            rr = r.move(0, -6) if hover else r
            ui.panel(s, rr, alpha=250 if hover else 230)
            ui.card_picture(s, (rr.x + 10, rr.y + 10, rr.w - 20, 110), pics[key])
            pygame.draw.rect(s, C_GOLD if hover else C_BORDER, rr, 4 if hover else 2, border_radius=12)
            r = rr
            y, mo, d = sc["date"]
            ui.draw_text(s, str(y), (r.centerx, r.y + 64), 72, (255, 255, 255), bold=True, anchor="center",
                         shadow=True)
            ui.draw_text(s, sc["title"].upper(), (r.x + 24, r.y + 140), 28, C_GOLD, bold=True)
            ui.draw_text(s, f"{d} {MONTHS[mo - 1]} {y}", (r.x + 24, r.y + 180), 17, C_DIM)
            for i, line in enumerate(ui.wrap(sc["desc"], 17, r.w - 48)):
                ui.draw_text(s, line, (r.x + 24, r.y + 215 + i * 24), 17)
            yy = r.y + 330
            ui.draw_text(s, "Фракции:", (r.x + 24, yy), 15, C_DIM)
            for i, (fname, f) in enumerate(sc["factions"].items()):
                pygame.draw.rect(s, f["color"], (r.x + 24, yy + 28 + i * 24, 14, 14))
                ui.draw_text(s, fname, (r.x + 46, yy + 24 + i * 24), 16)
        self.back.draw(s, m)
        self.custom.draw(s, m)


class CountrySelect(Screen):
    def __init__(self, app, mode, game=None):
        super().__init__(app)
        self.mode = mode
        self.client = game is not None
        self.online = False
        self.game = game or Game(app.world, mode, seed=random.randrange(1 << 30))
        ui.FLAG_MODE = mode
        r = app.renderer
        r.attach(self.game)
        r.zoom = 1.3
        r.center_on(*map_xy(18, 47))
        self.sel = SCENARIOS[mode]["majors"][0]
        self.drag = None
        self.buttons = []

    def _toggle_factions(self):
        if self.game.factions:
            self.game.disband_factions()
        else:
            diff = self.game.difficulty
            self.game = Game(self.app.world, self.mode, seed=random.randrange(1 << 30))
            self.game.difficulty = diff
            self.app.renderer.attach(self.game)

    def _taken(self, tag):
        return self.client and (tag == self.game.host_tag or tag in self.game.humans)

    def _start(self):
        if not self.sel or self._taken(self.sel):
            return
        if self.client:
            self.app.net.join(self.sel)
        elif self.online:
            import socket
            try:
                self.app.net = net.Server(socket.gethostname())
            except OSError as ex:
                self.online_err = f"Сервер не запустился: {ex}"
                return
        self.game.player = self.sel
        self.app.go(GameScreen(self.app, self.game))

    def _back(self):
        self.app.go(MainMenu(self.app) if self.client else ModeSelect(self.app))

    def handle(self, e):
        for b in self.buttons:
            if b.handle(e):
                return
        r = self.app.renderer
        if e.type == pygame.MOUSEWHEEL:
            m = pygame.mouse.get_pos()
            if m[0] > 400:
                r.zoom_at(1.15 ** e.y, *m)
        elif e.type == pygame.MOUSEBUTTONDOWN and e.button in (1, 2, 3) and e.pos[0] > 400:
            self.drag = (e.pos, False)
        elif e.type == pygame.MOUSEMOTION and self.drag:
            if abs(e.pos[0] - self.drag[0][0]) + abs(e.pos[1] - self.drag[0][1]) > 5:
                self.drag = (self.drag[0], True)
            if self.drag[1]:
                r.pan(-e.rel[0], -e.rel[1])
        elif e.type == pygame.MOUSEBUTTONUP and self.drag:
            moved = self.drag[1]
            self.drag = None
            if not moved and e.button == 1:
                p = r.province_at_screen(*e.pos)
                if 0 <= p < self.app.world.n_land:
                    self.sel = self.game.otag(p)
        elif e.type == pygame.KEYDOWN and e.key == pygame.K_RETURN:
            self._start()
        elif e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
            self._back()

    def update(self, dt):
        keys = pygame.key.get_pressed()
        dx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
        dy = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
        if dx or dy:
            self.app.renderer.pan(dx * 900 * dt, dy * 900 * dt)

    def draw(self, s):
        g = self.game
        r = self.app.renderer
        r.draw(s, g, show_units=False)
        m = pygame.mouse.get_pos()
        self.buttons = []
        tip = None
        p = r.province_at_screen(*m) if m[0] > 400 else -1
        if 0 <= p < g.world.n_land:
            c = g.countries[g.otag(p)]
            ui.tooltip(s, c.name, m)
        ui.panel(s, (0, 0, 400, SCREEN_H), alpha=240)
        sc = SCENARIOS[self.mode]
        ui.draw_text(s, sc["title"].upper(), (20, 16), 26, C_GOLD, bold=True)
        ui.draw_text(s, fmt_date(g.date), (20, 52), 17, C_DIM)
        ui.draw_text(s, "Великие державы", (20, 88), 16, C_DIM)
        for i, tag in enumerate(sc["majors"]):
            c = g.countries.get(tag)
            if not c:
                continue
            x, y = 20 + (i % 2) * 184, 112 + (i // 2) * 42
            b = ui.Button((x, y, 176, 36), "", lambda t=tag: setattr(self, "sel", t), size=14)
            b.active = tag == self.sel
            b.draw(s, m)
            ui.flag(s, (x + 6, y + 8, 30, 20), c.color, tag)
            name = c.name if len(c.name) < 19 else c.name[:18] + "…"
            ui.draw_text(s, name, (x + 42, y + 18), 14, anchor="midleft")
            self.buttons.append(b)
        y = 112 + ((len(sc["majors"]) + 1) // 2) * 42 + 16
        pygame.draw.line(s, C_BORDER, (20, y), (380, y))
        if self.sel and self.sel in g.countries:
            c = g.countries[self.sel]
            ui.flag(s, (20, y + 16, 96, 64), c.color, c.tag)
            for i, line in enumerate(ui.wrap(c.name, 22, 250, bold=True)[:2]):
                ui.draw_text(s, line, (130, y + 16 + i * 28), 22, bold=True)
            if c.faction:
                f = g.factions[c.faction]
                pygame.draw.rect(s, f["color"], (130, y + 76, 12, 12))
                ui.draw_text(s, c.faction, (148, y + 72), 15, C_TEXT)
            else:
                ui.draw_text(s, "Без фракции", (130, y + 72), 15, C_DIM)
            yy = y + 104
            pups = [p.name for p in g.countries.values() if p.overlord == c.tag and p.alive]
            if c.overlord:
                ui.draw_text(s, f"Марионетка: {g.countries[c.overlord].name}", (24, yy - 6), 15, C_GOLD, bold=True)
                ui.draw_text(s, "Воюет и мирится вместе с хозяином", (24, yy + 14), 13, C_DIM)
                yy += 40
            elif pups:
                for i, line in enumerate(ui.wrap("Марионетки: " + ", ".join(pups), 13, 350)[:2]):
                    ui.draw_text(s, line, (24, yy - 6 + i * 18), 13, C_GOLD)
                yy += 36
            if c.spirit:
                eff = ", ".join(f"{EFF.get(k, k)} {v:+.0%}" if k != "org" else f"{EFF[k]} {v:+d}"
                                for k, v in c.spirit[1].items())
                ui.draw_text(s, f"• {c.spirit[0]}", (24, yy), 16, C_GOLD, bold=True)
                for i, line in enumerate(ui.wrap(eff, 13, 350)[:2]):
                    ui.draw_text(s, line, (24, yy + 24 + i * 18), 13, C_DIM)
                yy += 66
            ships = sum(len(f.ships) for f in g.fleets.values() if f.owner == c.tag)
            rows = [("Провинций", int((g.owner == c.idx).sum())), ("Гражданские фабрики", c.civ),
                    ("Военные заводы", c.mil), ("Верфи", c.dock),
                    ("Дивизий", len(g.by_owner.get(c.tag, ()))), ("Кораблей", ships),
                    ("Людские ресурсы", fmt_people(c.manpower))]
            for k, v in rows:
                ui.draw_text(s, k, (24, yy), 16, C_DIM)
                ui.draw_text(s, str(v), (376, yy), 16, C_TEXT, bold=True, anchor="topright")
                yy += 26
            wars = sorted(g.enemies[c.tag])
            if wars:
                ui.draw_text(s, "В состоянии войны с:", (24, yy + 8), 15, C_BAD)
                names = ", ".join(g.countries[t].name for t in wars[:8]) + (" и др." if len(wars) > 8 else "")
                for i, line in enumerate(ui.wrap(names, 14, 350)[:max(0, (SCREEN_H - 318 - yy - 32) // 20)]):
                    ui.draw_text(s, line, (24, yy + 32 + i * 20), 14)
            else:
                ui.draw_text(s, "Мир", (24, yy + 8), 15, C_GOOD)
        if self.client:
            busy = self._taken(self.sel)
            ui.draw_text(s, "Эта страна уже занята игроком" if busy else "Вы подключились к серверу",
                         (20, SCREEN_H - 214), 16, C_BAD if busy else C_GOOD, bold=True)
        else:
            ob = ui.Button((20, SCREEN_H - 308, 360, 38), "Онлайн: ВКЛ — друзья в сети видят сервер" if self.online
                           else "Онлайн: ВЫКЛ", lambda: setattr(self, "online", not self.online), size=14, bold=True,
                           accent=C_BLUE if self.online else None,
                           tooltip="Второй компьютер в той же сети увидит вашу игру в главном меню")
            ob.active = self.online
            ob.draw(s, m)
            self.buttons.append(ob)
            if getattr(self, "online_err", ""):
                ui.draw_text(s, self.online_err, (410, SCREEN_H - 60), 16, C_BAD, shadow=True)
            fb = ui.Button((20, SCREEN_H - 262, 360, 38), "Фракции: ВКЛ" if g.factions or not SCENARIOS[self.mode]["factions"]
                           else "Фракции: ВЫКЛ — каждый сам за себя", self._toggle_factions, size=14, bold=True,
                           tooltip="Без фракций нет блоков: каждая страна воюет и дружит сама")
            fb.draw(s, m)
            self.buttons.append(fb)
            ui.draw_text(s, "Сложность", (20, SCREEN_H - 214), 15, C_DIM)
        for i, (key, (name, _, _)) in enumerate(() if self.client else DIFFICULTY.items()):
            b = ui.Button((20 + i * 91, SCREEN_H - 190, 86, 44), name, lambda k=key: setattr(g, "difficulty", k), size=13,
                          bold=True, accent=C_RED if key == "hardcore" else None, tooltip=DIFF_TIPS[key])
            b.active = g.difficulty == key
            b.draw(s, m)
            self.buttons.append(b)
            if b.rect.collidepoint(m):
                tip = DIFF_TIPS[key]
        play = ui.Button((20, SCREEN_H - 130, 360, 56), "ИГРАТЬ", self._start, size=24, bold=True,
                         enabled=bool(self.sel) and not self._taken(self.sel))
        back = ui.Button((20, SCREEN_H - 64, 360, 44), "Назад", self._back)
        for b in (play, back):
            b.draw(s, m)
            self.buttons.append(b)
        ui.draw_text(s, "Кликните по любой стране на карте", (410, SCREEN_H - 30), 16, C_TEXT, shadow=True)
        if self.sel in g.countries:
            ui.draw_leader(s, (418, 18, 120, 160), self.sel)
        if tip:
            ui.tooltip(s, tip, m)


class CustomEditor(Screen):
    PANEL_W = 420

    def __init__(self, app, mode="modern"):
        super().__init__(app)
        self.mode = mode
        self.game = Game(app.world, mode, seed=random.randrange(1 << 30))
        ui.FLAG_MODE = mode
        r = app.renderer
        r.attach(self.game)
        r.zoom = 1.3
        r.center_on(*map_xy(18, 47))
        self.brush = SCENARIOS[mode]["majors"][0]
        self.big = False
        self.painting = False
        self.rdrag = None
        self.mdrag = False
        self.naming = False
        self.msg = None
        self.buttons = []

    @property
    def bc(self):
        return self.game.countries[self.brush]

    def _new(self):
        g = self.game
        k = sum(1 for c in g.countries.values() if getattr(c, "custom", False)) + 1
        self.brush = g.add_country(f"Новая страна {k}", tag_color(f"N{k}{random.random()}"))
        self._rename()

    def _rename(self):
        self.naming = True
        pygame.key.start_text_input()

    def _end_name(self):
        if self.naming:
            self.naming = False
            self.bc.name = self.bc.name.strip() or self.brush
            pygame.key.stop_text_input()

    def _recolor(self):
        self.bc.color = tag_color(f"{self.brush}{random.random()}")
        self.game.dirty_all = True

    def _paint_at(self, pos):
        g, r, W = self.game, self.app.renderer, self.app.world
        p = r.province_at_screen(*pos)
        if not 0 <= p < W.n_land:
            return
        provs = [p] + ([q for q, _ in W.nbrs[p] if q < W.n_land] if self.big else [])
        g.paint(provs, self.brush)

    def _peace(self):
        self.game.peace_all()
        self.msg = "Все войны остановлены"

    def _start(self):
        g = self.game
        if not (g.owner == self.bc.idx).any():
            self.msg = "У выбранной страны нет земли — закрасьте ей хоть одну провинцию"
            return
        self._end_name()
        g.finalize_custom()
        g.player = self.brush
        self.app.go(GameScreen(self.app, g))

    def handle(self, e):
        r = self.app.renderer
        if self.naming and e.type == pygame.MOUSEBUTTONDOWN:
            self._end_name()
        if self.naming:
            if e.type == pygame.TEXTINPUT:
                self.bc.name = (self.bc.name + e.text)[:28]
                return
            if e.type == pygame.KEYDOWN:
                if e.key == pygame.K_BACKSPACE:
                    self.bc.name = self.bc.name[:-1]
                elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_ESCAPE):
                    self._end_name()
                return
        for b in self.buttons:
            if b.handle(e):
                return
        if e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
            self.app.go(ModeSelect(self.app))
        elif e.type == pygame.MOUSEWHEEL:
            m = pygame.mouse.get_pos()
            if m[0] > self.PANEL_W:
                r.zoom_at(1.15 ** e.y, *m)
        elif e.type == pygame.MOUSEBUTTONDOWN and e.pos[0] > self.PANEL_W:
            if e.button == 1:
                self.painting = True
                self._paint_at(e.pos)
            elif e.button == 3:
                self.rdrag = [e.pos, False]
            elif e.button == 2:
                self.mdrag = True
        elif e.type == pygame.MOUSEMOTION:
            if self.painting:
                self._paint_at(e.pos)
            if self.mdrag:
                r.pan(-e.rel[0], -e.rel[1])
            if self.rdrag:
                if abs(e.pos[0] - self.rdrag[0][0]) + abs(e.pos[1] - self.rdrag[0][1]) > 6:
                    self.rdrag[1] = True
                if self.rdrag[1]:
                    r.pan(-e.rel[0], -e.rel[1])
        elif e.type == pygame.MOUSEBUTTONUP:
            if e.button == 1:
                self.painting = False
            elif e.button == 2:
                self.mdrag = False
            elif e.button == 3 and self.rdrag:
                moved, self.rdrag = self.rdrag[1], None
                p = r.province_at_screen(*e.pos)
                if not moved and 0 <= p < self.app.world.n_land:
                    self.brush = self.game.otag(p)

    def update(self, dt):
        if not self.naming:
            keys = pygame.key.get_pressed()
            dx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
            dy = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
            if dx or dy:
                self.app.renderer.pan(dx * 900 * dt, dy * 900 * dt)
        self.app.renderer.update()

    def _b(self, s, rect, text, cb, **kw):
        b = ui.Button(rect, text, cb, **kw)
        b.draw(s, pygame.mouse.get_pos())
        self.buttons.append(b)
        return b

    def draw(self, s):
        g, r = self.game, self.app.renderer
        r.draw(s, g, show_units=False)
        m = pygame.mouse.get_pos()
        self.buttons = []
        if m[0] > self.PANEL_W:
            p = r.province_at_screen(*m)
            if 0 <= p < g.world.n_land:
                ui.tooltip(s, g.countries[g.otag(p)].name, m)
        x, W = 20, self.PANEL_W
        ui.panel(s, (0, 0, W, SCREEN_H), alpha=244)
        ui.draw_text(s, "СВОЙ МИР", (x, 16), 28, C_GOLD, bold=True)
        ui.draw_text(s, "Рисуйте границы как хотите", (x, 52), 15, C_DIM)
        ui.draw_text(s, "Эпоха (техника, армии, войны)", (x, 84), 14, C_DIM)
        for i, key in enumerate(["ww1", "ww2", "modern"]):
            b = self._b(s, (x + i * 128, 106, 120, 38), str(SCENARIOS[key]["date"][0]),
                        lambda k=key: self.app.go(CustomEditor(self.app, k)), size=16, bold=True)
            b.active = key == self.mode
            b.draw(s, m)
        y = 164
        pygame.draw.line(s, C_BORDER, (x, y), (W - 20, y))
        c = self.bc
        ui.draw_text(s, "Кисть — страна:", (x, y + 12), 14, C_DIM)
        ui.flag(s, (x, y + 38, 72, 48), c.color, c.tag)
        name = c.name + ("|" if self.naming and pygame.time.get_ticks() // 500 % 2 else "")
        for i, line in enumerate(ui.wrap(name, 20, W - 120, bold=True)[:2]):
            ui.draw_text(s, line, (x + 86, y + 36 + i * 26), 20, C_GOLD if self.naming else C_TEXT, bold=True)
        n = int((g.owner == c.idx).sum())
        ui.draw_text(s, f"Провинций: {n}", (x + 86, y + 90), 14, C_DIM)
        y += 122
        if self.naming:
            ui.draw_text(s, "Печатайте название, Enter — готово", (x, y), 14, C_GOLD)
            y += 24
        bw = (W - 52) // 2
        self._b(s, (x, y, bw, 38), "Новая страна", self._new, size=15, accent=C_GREEN)
        self._b(s, (x + bw + 12, y, bw, 38), "Переименовать", self._rename, size=15)
        y += 46
        self._b(s, (x, y, bw, 38), "Другой цвет", self._recolor, size=15)
        self._b(s, (x + bw + 12, y, bw, 38), "Кисть: большая" if self.big else "Кисть: 1 клетка",
                lambda: setattr(self, "big", not self.big), size=15)
        y += 46
        self._b(s, (x, y, W - 40, 38), "Мир во всём мире (убрать войны)", self._peace, size=15)
        y += 58
        for line in ["ЛКМ (тянуть) — закрасить землю", "ПКМ по стране — взять её кистью",
                     "ПКМ (тянуть) / WASD — двигать карту", "Колесо — масштаб",
                     "Страны без земли исчезнут, армии", "на чужой земле — расформируются,",
                     "новые страны получат пехоту."]:
            ui.draw_text(s, line, (x, y), 14, C_TEXT)
            y += 21
        if self.msg:
            for i, line in enumerate(ui.wrap(self.msg, 14, W - 40)[:3]):
                ui.draw_text(s, line, (x, y + 8 + i * 19), 14, C_GOLD)
        ui.draw_text(s, "Сложность", (x, SCREEN_H - 214), 15, C_DIM)
        for i, (key, (dname, _, _)) in enumerate(DIFFICULTY.items()):
            b = self._b(s, (x + i * 95, SCREEN_H - 190, 88, 44), dname, lambda k=key: setattr(g, "difficulty", k),
                        size=13, bold=True, accent=C_RED if key == "hardcore" else None)
            b.active = g.difficulty == key
            b.draw(s, m)
        self._b(s, (x, SCREEN_H - 130, W - 40, 56), f"ИГРАТЬ: {c.name[:18]}", self._start, size=20, bold=True,
                accent=C_GREEN)
        self._b(s, (x, SCREEN_H - 64, W - 40, 44), "Назад", lambda: self.app.go(ModeSelect(self.app)))


DIFF_TIPS = {
    "easy": "Ваши дивизии на 25% сильнее, враги слабее",
    "normal": "Честная игра",
    "hard": "Войска компьютера на 20% сильнее",
    "hardcore": "Войска компьютера на 25% сильнее + ТУМАН ВОЙНЫ:\nвы не видите чужие войска дальше своей границы\nи не знаете, сколько у других стран дивизий",
}

TABS = [("research", "Исследования", pygame.K_t), ("build", "Строительство", pygame.K_b),
        ("army", "Армия", pygame.K_u), ("gens", "Генералы", pygame.K_l), ("navy", "Флот", pygame.K_n),
        ("diplo", "Дипломатия", pygame.K_g), ("nations", "Нации", pygame.K_j)]
TOP_H = 54


class GameScreen(Screen):
    def __init__(self, app, game):
        super().__init__(app)
        self.game = game
        self.net = app.net
        self.guest = bool(self.net and self.net.is_client)
        ui.FLAG_MODE = game.mode
        audio.play_music("war")
        r = app.renderer
        r.attach(game)
        me = game.countries[game.player]
        r.zoom = 2.4
        r.center_on(float(app.world.cx[me.capital]), float(app.world.cy[me.capital]))
        self.sel_divs = set()
        self.sel_fleet = None
        self.sel_prov = None
        self.panel = None
        self.speed = 2
        self.paused = True
        self.acc = 0.0
        self.menu = False
        self.drag = None
        self.rdrag = None
        self.mdrag = False
        self.scroll = 0
        self.diplo_target = None
        self.confirm_war = 0.0
        self.spectate = False
        self.choose = False
        self.req = {"money": 100, "mp": 10, "civ": 1, "div": 1, "arms": 1}
        self._seen = 0
        game.__dict__.pop("_friends_hour", None)
        game._vis_hour = -1
        self.pick = None
        self.plan_edit = False
        self.aim = None
        self.stroke = None
        self.show_form = None
        self._fog_hour = None
        self.toast = None
        self.quick = False
        self._btns, self._modal, self._tips, self._block = [], [], [], []
        cities = list(app.world.cities.values())
        self._city_tree = cKDTree([(c["x"], c["y"]) for c in cities])
        self._city_names = [c["name"] for c in cities]
        if not me.research:
            game.messages.append((game.date, "Совет: выберите исследования (T), игра на паузе — пробел", C_GOLD))

    @property
    def me(self):
        return self.game.countries[self.game.player]

    def act(self, fn, *args, **kw):
        if self.guest:
            self.net.call(fn, args, kw, self.game)
            if fn.__name__ in net.ASK_HOST:
                return True, "Отправлено — ждём ответа"
        return fn(*args, **kw)

    def _net_sync(self):
        g = self.game
        if not self.net.alive:
            if not self.toast or self.toast[2] < 1:
                self._toast("Связь с хостом потеряна — выйдите в главное меню", C_BAD)
            return
        blob = self.net.take()
        if blob is None:
            return
        st = net.load_snapshot(blob).__dict__
        g.host_tag = st.pop("player", g.host_tag)
        for k in ("messages", "news", "dirty_all", "over", "_vis", "_vis_hour", "_friends",
                  "_friends_hour"):
            st.pop(k, None)
        for seq, d, text, col in st.get("inbox", {}).get(g.player, ()):
            if seq > self._seen:
                self._seen = seq
                g.messages.append((d, text, col))
                self._toast(text, col)
        self.paused, self.speed = st.pop("net_state", (self.paused, self.speed))
        dirty = st.pop("dirty", set())
        changed = np.nonzero((st["owner"] != g.owner) | (st["controller"] != g.controller))[0]
        g.__dict__.update(st)
        g.news = []
        g.dirty |= dirty | set(changed.tolist())
        g._vis_hour, g._friends_hour = -1, None
        g.humans = frozenset(g.humans | {g.host_tag})
        g.over = None if g.countries[g.player].alive or self.spectate else "defeat"

    def prov_name(self, p):
        W = self.app.world
        if p >= W.n_land:
            return "Морская зона"
        c = W.cities.get(p)
        if c:
            return c["name"]
        _, i = self._city_tree.query((W.cx[p], W.cy[p]))
        return f"окр. {self._city_names[i]}"

    def btn(self, s, rect, text, cb, modal=False, **kw):
        b = ui.Button(rect, text, cb, **kw)
        b.draw(s, pygame.mouse.get_pos())
        (self._modal if modal else self._btns).append(b)
        if kw.get("tooltip"):
            self._tips.append((b.rect, kw["tooltip"]))
        return b

    def hot(self, rect, cb, tip=None):
        b = ui.Button(rect, "", cb)
        self._btns.append(b)
        if tip:
            self._tips.append((b.rect, tip))

    def over_ui(self, pos):
        return any(r.collidepoint(pos) for r in self._block)

    def handle(self, e):
        g = self.game
        r = self.app.renderer
        if e.type == pygame.KEYDOWN:
            self._key(e)
            return
        if self.menu or g.over or g.news:
            for b in self._modal:
                if b.handle(e):
                    return
            return
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
            for b in reversed(self._btns):
                if b.handle(e):
                    return
        if e.type == pygame.MOUSEWHEEL:
            m = pygame.mouse.get_pos()
            if self.over_ui(m):
                self.scroll = max(0, self.scroll - e.y * 40)
            else:
                r.zoom_at(1.18 ** e.y, *m)
            return
        if e.type == pygame.MOUSEBUTTONDOWN:
            if self.over_ui(e.pos) or e.button > 3:
                return
            if e.button == 1:
                self.drag = e.pos
            elif e.button == 2:
                self.mdrag = True
            elif e.button == 3:
                self.rdrag = [e.pos, False]
        elif e.type == pygame.MOUSEMOTION:
            if self.drag and self.plan_edit and not pygame.key.get_mods() & pygame.KMOD_SHIFT:
                if self.stroke is None:
                    self.stroke = [self.drag]
                if abs(e.pos[0] - self.stroke[-1][0]) + abs(e.pos[1] - self.stroke[-1][1]) > 6:
                    self.stroke.append(e.pos)
            if self.mdrag:
                r.pan(-e.rel[0], -e.rel[1])
            if self.rdrag:
                if abs(e.pos[0] - self.rdrag[0][0]) + abs(e.pos[1] - self.rdrag[0][1]) > 8:
                    self.rdrag[1] = True
                if self.rdrag[1]:
                    r.pan(-e.rel[0], -e.rel[1])
        elif e.type == pygame.MOUSEBUTTONUP:
            if e.button == 2:
                self.mdrag = False
            elif e.button == 1 and self.drag:
                start, self.drag = self.drag, None
                stroke, self.stroke = self.stroke, None
                if stroke and len(stroke) > 2:
                    self._plan_stroke(stroke + [e.pos])
                elif abs(e.pos[0] - start[0]) + abs(e.pos[1] - start[1]) < 6:
                    self._click(e.pos)
                else:
                    rect = pygame.Rect(min(start[0], e.pos[0]), min(start[1], e.pos[1]),
                                       abs(e.pos[0] - start[0]), abs(e.pos[1] - start[1]))
                    ids = r.divisions_in_rect(g, rect, g.player)
                    if pygame.key.get_mods() & pygame.KMOD_SHIFT:
                        self.sel_divs |= set(ids)
                    else:
                        self.sel_divs = set(ids)
                    if ids:
                        self.sel_fleet = None
                        self.sel_prov = None
            elif e.button == 3 and self.rdrag:
                moved = self.rdrag[1]
                self.rdrag = None
                if not moved:
                    self._order(e.pos)

    def _key(self, e):
        g = self.game
        k = e.key
        if k == pygame.K_ESCAPE:
            if self.aim is not None:
                self.aim = None
            elif self.quick:
                self.quick = False
            elif self.pick:
                self.pick = None
            elif self.plan_edit:
                self.plan_edit = False
            elif self.menu:
                self.menu = False
            elif self.panel:
                self.panel = None
            elif self.sel_divs or self.sel_fleet or self.sel_prov is not None:
                self.sel_divs, self.sel_fleet, self.sel_prov = set(), None, None
            else:
                self.menu = True
            return
        if g.news and k in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_KP_ENTER) and not self.menu:
            if not g.news[0]["options"]:
                g.answer_news(None, g.news[0])
            return
        if self.menu or g.over:
            return
        if k == pygame.K_SPACE:
            self.paused = not self.paused
        elif pygame.K_1 <= k <= pygame.K_5:
            self.speed = k - pygame.K_0
            self.paused = False
        elif k in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS):
            self.speed = min(5, self.speed + 1)
        elif k in (pygame.K_MINUS, pygame.K_KP_MINUS):
            self.speed = max(1, self.speed - 1)
        elif k == pygame.K_TAB:
            r = self.app.renderer
            r.set_mode("factions" if r.mode == "political" else "political")
        elif k == pygame.K_m:
            self._toast("Музыка выключена" if audio.toggle_mute() else "Музыка включена")
        elif k == pygame.K_F5:
            self._save()
        elif k == pygame.K_F9:
            self._load()
        elif k == pygame.K_h:
            W = self.app.world
            self.app.renderer.center_on(float(W.cx[self.me.capital]), float(W.cy[self.me.capital]))
        elif k == pygame.K_DELETE:
            self._stop()
        elif k == pygame.K_p:
            self._plan_open()
        else:
            for key, _, hk in TABS:
                if k == hk:
                    self._toggle(key)

    def _toggle(self, key):
        self.panel = None if self.panel == key else key
        self.scroll = 0

    def _click(self, pos):
        g = self.game
        r = self.app.renderer
        if self.choose:
            p = r.province_at_screen(*pos)
            if 0 <= p < g.world.n_land:
                self._switch(g.otag(p))
            return
        if self.aim is not None:
            ok, text = self.act(g.strike, self.me.tag, "missile", r.province_at_screen(*pos), base=self.aim)
            self._toast(text, C_GOOD if ok else C_BAD)
            if ok:
                self.aim = None
            return
        if self.pick:
            p = r.province_at_screen(*pos)
            if g.can_give(self.pick["target"], p):
                self.pick["provs"] ^= {p}
            elif 0 <= p < g.world.n_land:
                self._toast("Эту провинцию попросить нельзя (чужая, оккупирована или столица)", C_BAD)
            return
        if self.plan_edit:
            p = r.province_at_screen(*pos)
            if 0 <= p < g.world.n_land and not self.act(g.plan_toggle, p, g.player):
                self._toast("Цель плана — чужая провинция (не своя и не союзная)", C_BAD)
            return
        shift = pygame.key.get_mods() & pygame.KMOD_SHIFT
        d = r.pick_division(g, *pos, prefer=g.player)
        if d is not None and d.owner == g.player:
            stack = {d.id} if d.path and d.progress > 0 else \
                {i for i in g.prov_units.get(d.prov, ()) if g.divisions[i].owner == g.player
                 and not (g.divisions[i].path and g.divisions[i].progress > 0)}
            if shift:
                self.sel_divs ^= stack
            else:
                self.sel_divs = stack
            self.sel_fleet, self.sel_prov = None, None
            return
        f = r.pick_fleet(g, *pos)
        if f is not None and f.owner == g.player:
            self.sel_fleet, self.sel_divs, self.sel_prov = f.id, set(), None
            return
        p = r.province_at_screen(*pos)
        self.sel_divs, self.sel_fleet = set(), None
        self.sel_prov = p if p >= 0 else None
        if p is not None and 0 <= p < g.world.n_land:
            self.diplo_target = g.otag(p)

    def _order(self, pos):
        g = self.game
        p = self.app.renderer.province_at_screen(*pos)
        if p < 0:
            return
        n_land = g.world.n_land
        if self.sel_divs and p < n_land:
            if self.act(g.order_move, list(self.sel_divs), p) == 0:
                self._toast("Туда не пройти: нужен доступ или война", C_BAD)
        elif self.sel_fleet is not None and p >= n_land:
            if not self.act(g.order_fleet, self.sel_fleet, p):
                self._toast("Флот туда не доплывёт", C_BAD)
        elif self.sel_divs and p >= n_land:
            self._toast("Дивизии плывут, только если цель — берег", C_DIM)

    def _border(self):
        g = self.game
        key = (g.hour, g.player)
        if getattr(self, "_border_key", None) != key:
            W, n = g.world, g.world.n_land
            a, b = W.adj_a, W.adj_b
            land = (a < n) & (b < n)
            a, b = a[land], b[land]
            side = np.isin(g.controller, [c.idx for t, c in g.countries.items() if g.allied(g.player, t)])
            cnt = np.bincount(np.concatenate([g.controller[b[side[a]]], g.controller[a[side[b]]]]),
                              minlength=len(g.tags))
            self._border_cache = {g.tags[i]: int(cnt[i]) for i in np.nonzero(cnt)[0]}
            self._border_key = key
        return self._border_cache

    def _front(self, tag):
        n = self.act(self.game.order_front, sorted(self.sel_divs), tag)
        self._toast(f"На фронт с «{self.game.countries[tag].name}» идут дивизий: {n}" if n else
                    "Нет общей границы с этой страной", C_GOOD if n else C_BAD)

    def _stop(self):
        self.act(self.game.stop_units, sorted(self.sel_divs), self.sel_fleet)

    def _toast(self, text, color=C_TEXT):
        self.toast = [text, color, 3.0]

    def _save(self):
        self.game.save()
        self._toast("Игра сохранена (F9 — загрузить)", C_GOOD)

    def _load(self):
        if self.guest:
            self._toast("Гость не может загружать — это делает хост", C_BAD)
            return
        g = Game.load(self.app.world)
        if g:
            self.app.go(GameScreen(self.app, g))
        else:
            self._toast("Нет сохранения или оно от старой карты", C_RED)

    def update(self, dt):
        g = self.game
        r = self.app.renderer
        if self.guest:
            self._net_sync()
        elif self.net:
            self.net.tick(g, self.paused or self.menu or bool(g.news), self.speed)
        if not self.guest and not self.paused and not self.menu and not g.over and not g.news:
            self.acc += SPEEDS[self.speed] * dt
            steps = int(self.acc)
            if steps > 40:
                steps, self.acc = 40, 0.0
            else:
                self.acc -= steps
            deadline = time.perf_counter() + 0.025
            for _ in range(steps):
                g.step_hour()
                if g.over or g.news or time.perf_counter() > deadline:
                    self.acc = min(self.acc, 1.0)
                    break
        self._sync_fog()
        r.update()
        keys = pygame.key.get_pressed()
        if not self.menu:
            dx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
            dy = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
            if dx or dy:
                r.pan(dx * 900 * dt, dy * 900 * dt)
        self.sel_divs = {i for i in self.sel_divs if i in g.divisions}
        if self.sel_fleet is not None and self.sel_fleet not in g.fleets:
            self.sel_fleet = None
        if self.toast:
            self.toast[2] -= dt
            if self.toast[2] <= 0:
                self.toast = None
        self.confirm_war = max(0.0, self.confirm_war - dt)

    def _sync_fog(self):
        g, r = self.game, self.app.renderer
        if self._fog_hour == g.hour and (r.fog is None) == (g.difficulty != "hardcore"):
            return
        self._fog_hour = g.hour
        vis = None if self.spectate else g.visible()
        if vis is None:
            if r.fog is not None:
                r.fog, g.dirty_all = None, True
            return
        if r.fog is None:
            r.fog, g.dirty_all = vis.copy(), True
            return
        n = g.world.n_land
        changed = np.nonzero(vis[:n] != r.fog[:n])[0]
        r.fog = vis.copy()
        g.dirty.update(changed.tolist())

    def _plan_open(self):
        self.plan_edit = not self.plan_edit
        self.pick = None
        if self.plan_edit:
            self.panel = None
            if self.sel_divs and not self.game.plan["divs"]:
                self.act(self.game.plan_set_divs, sorted(self.sel_divs), self.game.player)
            self._toast("Обведите мышью зону — все провинции внутри станут целями", C_GOLD)

    def _plan_stroke(self, pts):
        g, r = self.game, self.app.renderer
        W = g.world
        added = 0
        mp = [r.to_map(*p) for p in pts]
        span = max(max(x for x, _ in mp) - min(x for x, _ in mp), max(y for _, y in mp) - min(y for _, y in mp))
        if len(mp) > 6 and math.dist(mp[0], mp[-1]) < max(12.0, span * 0.35):
            added = self.act(g.plan_zone, mp, g.player)
            self.act(g.plan_add, [], mp[::2] + [mp[0]], g.player)
            if not g.plan["divs"]:
                self.act(g.plan_set_divs, sorted(self.sel_divs or self._divs_near(*mp[0], radius=max(70, span))),
                         g.player)
            self._toast(f"Зона: +{added} целей · дивизий в плане {len(g.plan['divs'])}", C_GOOD if added else C_DIM)
            return
        provs = []
        for (x0, y0), (x1, y1) in zip(mp, mp[1:]):
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 2))
            for k in range(n + 1):
                p = int(W.province_at(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n))
                if 0 <= p < W.n_land and p not in provs:
                    provs.append(p)
        added = self.act(g.plan_add, provs, mp[::2] + [mp[-1]], g.player)
        if not g.plan["divs"]:
            self.act(g.plan_set_divs, sorted(self.sel_divs or self._divs_near(*mp[0])), g.player)
        self._toast(f"Стрелка: +{added} целей · дивизий в плане {len(g.plan['divs'])}", C_GOOD if added else C_DIM)

    def _divs_near(self, x, y, radius=70, limit=24):
        W, g = self.app.world, self.game
        ds = [d for d in g.by_owner.get(g.player, ()) if d.id in g.divisions and d.prov < W.n_land]
        ds = [d for d in ds if (W.cx[d.prov] - x) ** 2 + (W.cy[d.prov] - y) ** 2 < radius ** 2]
        ds.sort(key=lambda d: (W.cx[d.prov] - x) ** 2 + (W.cy[d.prov] - y) ** 2)
        return {d.id for d in ds[:limit]}

    def _draw_arrow(self, s, pts, color, width=7):
        if len(pts) < 2:
            return
        pygame.draw.lines(s, (20, 10, 10), False, pts, width + 4)
        pygame.draw.lines(s, color, False, pts, width)
        (x0, y0), (x1, y1) = pts[-2], pts[-1]
        a = math.atan2(y1 - y0, x1 - x0)
        size = width * 3
        head = [(x1 + math.cos(a) * size * 0.6, y1 + math.sin(a) * size * 0.6),
                (x1 + math.cos(a + 2.5) * size, y1 + math.sin(a + 2.5) * size),
                (x1 + math.cos(a - 2.5) * size, y1 + math.sin(a - 2.5) * size)]
        pygame.draw.polygon(s, (20, 10, 10), head)
        pygame.draw.polygon(s, color, [((hx * 5 + x1) / 6, (hy * 5 + y1) / 6) for hx, hy in head])

    def _plan_targets(self, s):
        r = self.app.renderer
        r.draw_regions(s, self.game.plan["targets"], (255, 70, 50), 100)
        for arrow in self.game.plan["arrows"]:
            self._draw_arrow(s, [r.to_screen(x, y) for x, y in arrow], (235, 60, 45))

    def _plan_bar(self, s):
        g, pl = self.game, self.game.plan
        rect = pygame.Rect(SCREEN_W // 2 - 420, SCREEN_H - 136, 840, 124)
        ui.panel(s, rect, alpha=248)
        self._block.append(rect)
        hot = any(g.at_war(g.player, g.ctag(p)) for p in pl["targets"])
        status = ("идёт наступление" if hot else "ждёт объявления войны") if pl["active"] else "не начат"
        ui.draw_text(s, "ПЛАН НАСТУПЛЕНИЯ", (rect.x + 16, rect.y + 10), 18, C_GOLD, bold=True)
        ui.draw_text(s, f"Целей: {len(pl['targets'])} · дивизий в плане: {len(pl['divs'])} · {status}",
                     (rect.x + 220, rect.y + 12), 15, C_GOOD if pl["active"] else C_TEXT)
        ui.draw_text(s, "Обведите ЛКМ зону — возьмём всё внутри · линия — стрелка · клик — цель/убрать · "
                        "Shift+рамка — дивизии", (rect.x + 16, rect.y + 40), 13, C_DIM)
        bw, y = 196, rect.y + 72
        self.btn(s, (rect.x + 16, y, bw, 40), f"Взять выделенные ({len(self.sel_divs)})",
                 lambda: self._toast(f"В плане дивизий: {self.act(g.plan_set_divs, sorted(self.sel_divs), g.player)}",
                                     C_GOOD), size=14,
                 enabled=bool(self.sel_divs))
        if pl["active"]:
            self.btn(s, (rect.x + 22 + bw, y, bw, 40), "Остановить", lambda: self.act(g.plan_control, g.player, "stop"), size=15,
                     accent=C_RED)
        else:
            self.btn(s, (rect.x + 22 + bw, y, bw, 40), "Начать наступление", self._plan_start, size=15,
                     accent=C_GREEN, enabled=bool(pl["targets"] and pl["divs"]))
        self.btn(s, (rect.x + 28 + 2 * bw, y, bw, 40), "Очистить план",
                 lambda: self.act(g.plan_control, g.player, "clear"), size=15)
        self.btn(s, (rect.x + 34 + 3 * bw, y, bw, 40), "Готово", lambda: setattr(self, "plan_edit", False), size=15)

    def _plan_start(self):
        g = self.game
        self.act(g.plan_control, g.player, "start")
        if any(g.at_war(g.player, g.ctag(p)) for p in g.plan["targets"]):
            self._toast("Вперёд! Дивизии идут к целям плана", C_GOOD)
        else:
            self._toast("План готов: наступление начнётся, как только объявите войну", C_GOLD)

    def draw(self, s):
        g = self.game
        r = self.app.renderer
        m = pygame.mouse.get_pos()
        hover = None
        if not self.over_ui(m) and not self.menu:
            hover = r.province_at_screen(*m)
        self._btns, self._modal, self._tips, self._block = [], [], [], []
        r.draw(s, g, self.sel_divs, g.player, self.sel_prov, self.sel_fleet, hover)
        if self.drag and not self.stroke:
            x0, y0 = self.drag
            rect = pygame.Rect(min(x0, m[0]), min(y0, m[1]), abs(m[0] - x0), abs(m[1] - y0))
            if rect.w + rect.h > 6:
                pygame.draw.rect(s, (255, 230, 90), rect, 1)
        if g.plan["targets"] and (self.plan_edit or g.plan["active"]):
            self._plan_targets(s)
        if self.stroke and len(self.stroke) > 1:
            self._draw_arrow(s, self.stroke + [m], (255, 120, 90), 6)
        if self.aim is not None and not g.silo_ready(self.me, self.aim):
            self.aim = None
        if self.aim is not None:
            W = g.world
            bx, by = r.to_screen(float(W.cx[self.aim]), float(W.cy[self.aim]))
            ex, _ = r.to_screen(float(W.cx[self.aim]) + g.missile_range(self.me), float(W.cy[self.aim]))
            pygame.draw.circle(s, (255, 90, 60), (int(bx), int(by)), int(ex - bx), 2)
            self._draw_arrow(s, [(bx, by), m], (255, 90, 60), 4)
            ui.draw_text(s, "Кликните по вражеской провинции — пуск ракеты · Esc — отмена",
                         (SCREEN_W // 2, TOP_H + 60), 18, C_GOLD, bold=True, anchor="center", shadow=True)
        if self.show_form and self.panel == "nations":
            self._form_overlay(s)
        self._topbar(s, m)
        self._tabs(s)
        if self.pick:
            self._pick_bar(s)
        elif self.plan_edit:
            self._plan_bar(s)
        elif not self.panel:
            self._info(s)
            self._messages(s)
        {"research": self._research, "build": self._build, "army": self._army, "navy": self._navy,
         "diplo": self._diplo, "gens": self._generals, "nations": self._nations}.get(self.panel, lambda s: None)(s)
        if not self.menu and not g.over:
            self._offers(s)
            if self.spectate or self.choose:
                self._spectate_bar(s)
        if self.toast:
            w = ui.font(20, True).size(self.toast[0])[0] + 40
            box = pygame.Rect(SCREEN_W // 2 - w // 2, TOP_H + 8, w, 36)
            ui.panel(s, box, alpha=225)
            ui.draw_text(s, self.toast[0], box.center, 20, self.toast[1], bold=True, anchor="center", shadow=True)
        elif self.paused and not self.menu and not g.over:
            ui.draw_text(s, "ПАУЗА · пробел — продолжить", (SCREEN_W // 2, TOP_H + 26), 18, C_GOLD, bold=True,
                         anchor="center", shadow=True)
        if not (self.panel or self.pick or self.plan_edit or self.sel_divs or self.sel_fleet is not None
                or self.sel_prov is not None):
            ui.draw_text(s, "ЛКМ — выбрать · рамка — выделить войска · ПКМ — приказ · колесо — масштаб · "
                            "1–5 — скорость · P — план · Esc — меню", (SCREEN_W // 2 - 120, SCREEN_H - 12), 13, C_TEXT,
                         anchor="midbottom", shadow=True)
        if hover is not None and 0 <= hover < g.world.n_land and not self.panel:
            c = g.countries[g.ctag(hover)]
            txt = f"{self.prov_name(hover)} — {c.name}"
            if g.controller[hover] != g.owner[hover]:
                txt += f"\nЗахвачена у: {g.countries[g.otag(hover)].name} (до мира)"
            t = g.world.terrain[hover]
            if t:
                txt += f"\n{TERRAIN[t][0]}: защита +{TERRAIN[t][1] - 1:.0%}, атака {TERRAIN[t][2] - 1:.0%}"
            if r.fog is not None and not r.fog[hover]:
                txt += "\nТуман войны — войск не видно"
            ui.tooltip(s, txt, m)
        if self.menu:
            self._menu(s)
        elif g.over:
            self._game_over(s)
        elif g.news:
            self._news(s)
        else:
            for rect, tip in self._tips:
                if rect.collidepoint(m):
                    ui.tooltip(s, tip, m)
                    break

    def _offers(self, s):
        g = self.game
        mine = [o for o in g.__dict__.get("offers", ()) if o["to"] == g.player][:4]
        for i, o in enumerate(mine):
            fc = g.countries[o["from"]]
            rect = pygame.Rect(SCREEN_W // 2 - 360, TOP_H + 52 + i * 62, 720, 54)
            ui.panel(s, rect, alpha=248)
            self._block.append(rect)
            ui.flag(s, (rect.x + 12, rect.y + 12, 45, 30), fc.color, fc.tag)
            text = f"{fc.name} {g.offer_text(o)}"
            ui.draw_text(s, text if len(text) < 52 else text[:51] + "…", (rect.x + 68, rect.centery), 16, C_GOLD,
                         bold=True, anchor="midleft")
            for j, (label, yes, col) in enumerate((("Принять", True, C_GREEN), ("Отказать", False, C_RED))):
                self.btn(s, (rect.right - 228 + j * 112, rect.y + 9, 104, 36), label,
                         lambda oid=o["id"], y=yes: self._ask(self.act(g.answer_offer, g.player, oid, y)), size=15,
                         bold=True, accent=col)
            if o["kind"] == "req" and o["req"] == "prov":
                for p in o["provs"]:
                    self.app.renderer._draw_outline(s, p, (255, 200, 80), 120)

    def _topbar(self, s, m):
        g, c = self.game, self.me
        rect = pygame.Rect(0, 0, SCREEN_W, TOP_H)
        ui.panel(s, rect, alpha=245)
        self._block.append(rect)
        ui.flag(s, (10, 8, 56, 38), c.color, c.tag)
        ui.draw_text(s, c.name, (76, 6), 19, bold=True)
        if c.faction:
            pygame.draw.rect(s, g.factions[c.faction]["color"], (76, 34, 10, 10))
            pygame.draw.rect(s, C_BORDER, (76, 34, 10, 10), 1)
        ui.draw_text(s, c.faction or "Без фракции", (92 if c.faction else 76, 30), 14, C_DIM)
        ships = sum(len(f.ships) for f in g.fleets.values() if f.owner == c.tag)
        chips = [("Деньги", f"{c.money:,.0f} $".replace(",", " "),
                  f"Казна, $ млн. За день: {c.income:+.1f} $\nДоход: фабрики, города, победные очки\n"
                  f"Расход: {UPKEEP_DIV} $ на дивизию в день и корабли\nВ долгах дивизии не пополняются!"),
                 ("Люди", fmt_people(c.manpower), f"Людские ресурсы\n+{c.mp_gain:.1f} тыс. в день"),
                 ("Фабрики", c.civ, "Гражданские фабрики: строят здания\nпо 10 на проект"),
                 ("Заводы", c.mil, "Военные заводы: выпускают дивизии\nпо 15 на линию"),
                 ("Верфи", c.dock, "Верфи: строят корабли"),
                 ("Дивизии", len(g.by_owner.get(c.tag, ())), "Сухопутные дивизии"),
                 ("Корабли", ships, "Корабли во всех флотах"),
                 ("Наука", f"{len(c.research)}/{c.slots}", "Активные исследования / слоты")]
        x = 330
        for label, val, tip in chips:
            r = pygame.Rect(x, 6, 106, 40)
            ui.chunky(s, r, C_PANEL2, radius=8, depth=3)
            ui.draw_text(s, label, (r.x + 8, r.y + 2), 12, C_DIM)
            col = C_BAD if label == "Наука" and len(c.research) < c.slots or label == "Деньги" and c.money < 0 \
                else C_GOLD if label == "Деньги" else C_TEXT
            ui.draw_text(s, str(val), (r.x + 8, r.y + 16), 17, col, bold=True)
            if label == "Деньги":
                ui.draw_text(s, f"{c.income:+.0f}", (r.right - 6, r.y + 2), 12, C_GOOD if c.income >= 0 else C_BAD,
                             anchor="topright")
            self._tips.append((r, tip))
            x += 112
        ui.draw_text(s, fmt_date(g.date), (SCREEN_W - 210, 6), 20, C_GOLD, bold=True, anchor="topright")
        ui.draw_text(s, f"{g.hour % 24:02d}:00", (SCREEN_W - 210, 32), 14,
                     C_DIM, anchor="topright")
        for i in range(1, 6):
            r = pygame.Rect(SCREEN_W - 196 + (i - 1) * 22, 12, 18, 30)
            on = i <= self.speed
            pygame.draw.rect(s, C_GOLD if on and not self.paused else (120, 110, 70) if on else C_PANEL2, r,
                             border_radius=5)
            pygame.draw.rect(s, (10, 12, 18), r, 2, border_radius=5)
            self.hot(r, lambda i=i: self._set_speed(i), f"Скорость {i} (клавиши 1–5)")
        pr = pygame.Rect(SCREEN_W - 82, 10, 70, 34)
        self.btn(s, pr, "ПАУЗА" if self.paused else "ИДЁТ", lambda: setattr(self, "paused", not self.paused),
                 size=13, bold=True, tooltip="Пробел — пауза")
        mb = pygame.Rect(SCREEN_W - 160, TOP_H + 8, 150, 30)
        mode = self.app.renderer.mode
        self.btn(s, mb, "Карта: " + ("фракции" if mode == "factions" else "страны"),
                 lambda: self.app.renderer.set_mode("factions" if mode == "political" else "political"),
                 size=14, tooltip="Tab — режим карты")
        self._block.append(mb)
        sv = pygame.Rect(SCREEN_W - 160, TOP_H + 44, 150, 30)
        self.btn(s, sv, "Меню (Esc)", lambda: setattr(self, "menu", True), size=14)
        self._block.append(sv)
        qs = pygame.Rect(SCREEN_W - 160, TOP_H + 80, 150, 30)
        b = self.btn(s, qs, "Настройки", lambda: setattr(self, "quick", not self.quick), size=14,
                     tooltip="Быстрые настройки графики и звука")
        b.active = self.quick
        b.draw(s, m)
        self._block.append(qs)
        if self.quick:
            self._quick(s)

    def _quick(self, s):
        rows = [("Рельеф", "relief"), ("Плавная карта", "smooth"), ("Названия стран", "labels"),
                ("Города", "cities"), ("Взрывы", "effects"), ("Звук кнопок", "sound")]
        rect = pygame.Rect(SCREEN_W - 340, TOP_H + 118, 330, 104 + len(rows) * 38 + 96)
        ui.panel(s, rect, alpha=250, title="Быстрые настройки")
        self._block.append(rect)
        x, y = rect.x + 14, rect.y + 46
        bw = (rect.w - 40) // 2
        for i, key in enumerate(PRESETS):
            self.btn(s, (x + i * (bw + 12), y, bw, 34), PRESETS[key][0], lambda k=key: apply_preset(self.app, k),
                     size=15, bold=True, accent=C_GREEN if key == "pretty" else (150, 120, 60))
        y += 46
        for name, key in rows:
            ui.draw_text(s, name, (x, y + 8), 15)
            b = self.btn(s, (rect.right - 104, y, 90, 30), _onoff(GFX[key]),
                         lambda k=key: toggle_gfx(self.app, k), size=13, bold=True)
            b.active = GFX[key]
            b.draw(s, pygame.mouse.get_pos())
            y += 38
        ui.draw_text(s, f"Музыка: {GFX['music']}%", (x, y + 8), 15)
        self.btn(s, (rect.right - 104, y, 42, 30), "-", lambda: self._vol(-10), size=16)
        self.btn(s, (rect.right - 56, y, 42, 30), "+", lambda: self._vol(10), size=16)
        y += 42
        self.btn(s, (x, y, rect.w - 28, 34), "Все настройки…",
                 lambda: (setattr(self, "quick", False), self.app.go(SettingsScreen(self.app, self))), size=14)

    def _vol(self, d):
        GFX["music"] = max(0, min(100, GFX["music"] + d))
        audio.set_volume()
        save_gfx()

    def _set_speed(self, i):
        self.speed = i
        self.paused = False

    def _tabs(self, s):
        for i, (key, name, hk) in enumerate(TABS):
            r = pygame.Rect(8, TOP_H + 10 + i * 46, 152, 40)
            b = self.btn(s, r, name, lambda k=key: self._toggle(k), size=15,
                         tooltip=f"Клавиша {pygame.key.name(hk).upper()}")
            b.active = self.panel == key
            b.draw(s, pygame.mouse.get_pos())
            self._block.append(r)
        r = pygame.Rect(8, TOP_H + 10 + len(TABS) * 46, 152, 40)
        b = self.btn(s, r, "План (P)", self._plan_open, size=15, accent=(200, 90, 60),
                     tooltip="План наступления: отметьте, что захватить,\nи дивизии сами пойдут в атаку, когда начнётся война")
        b.active = self.plan_edit
        b.draw(s, pygame.mouse.get_pos())
        self._block.append(r)
        if len(self.me.research) < self.me.slots:
            pygame.draw.circle(s, C_BAD, (150, TOP_H + 18), 5)

    def _panel(self, s, w, title, h=None):
        rect = pygame.Rect(170, TOP_H + 10, w, h or SCREEN_H - TOP_H - 20)
        ui.panel(s, rect, alpha=252, title=title)
        self._block.append(rect)
        self.btn(s, (rect.right - 34, rect.y + 6, 28, 26), "×", lambda: self._toggle(self.panel), size=14)
        return rect

    def _research(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, SCREEN_W - 190, "Исследования")
        rb = c.bonus.get("research", 0)
        y = rect.y + 50
        for i in range(c.slots):
            box = pygame.Rect(rect.x + 16 + i * 330, y, 320, 60)
            ui.chunky(s, box, C_PANEL2, radius=10, depth=3)
            if i < len(c.research):
                tid, prog = c.research[i]
                t = TECHS[tid]
                total = research_days(t, g.date.year, rb)
                ui.card_picture(s, (box.x + 6, box.y + 6, 72, 48), f"tech/{tid}.jpg")
                ui.draw_text(s, t["name"], (box.x + 86, box.y + 6), 15, bold=True)
                ui.bar(s, (box.x + 86, box.y + 34, box.w - 150, 10), prog / total, (80, 190, 255))
                ui.draw_text(s, f"{max(0, int(total - prog))} дн.", (box.right - 10, box.y + 32), 13, C_DIM,
                             anchor="topright")
                self.btn(s, (box.right - 28, box.y + 4, 22, 20), "×",
                         lambda tid=tid: self.act(c.stop_research, tid), size=12)
            else:
                ui.draw_text(s, "Свободно! Нажми на технологию ниже", (box.x + 14, box.y + 20), 15, C_GOLD, bold=True)
        colw = (rect.w - 32) // len(CATEGORIES)
        y0 = y + 76
        rowh = min(64, (rect.bottom - y0 - 36) // max(len(v) for v in BY_CAT.values()))
        active = {r[0]: r[1] for r in c.research}
        m = pygame.mouse.get_pos()
        hov = None
        for ci, (cat, cname) in enumerate(CATEGORIES):
            cx = rect.x + 16 + ci * colw
            ui.draw_text(s, cname.upper(), (cx + 4, y0), 16, C_GOLD, bold=True, shadow=True)
            for k, t in enumerate(BY_CAT[cat]):
                b = pygame.Rect(cx, y0 + 28 + k * rowh, colw - 10, rowh - 6)
                tid = t["id"]
                if tid in c.techs:
                    bg, fg = (46, 132, 70), C_TEXT
                elif tid in active:
                    bg, fg = (40, 110, 200), C_TEXT
                elif c.can_research(tid):
                    bg, fg = (196, 140, 30), C_TEXT
                else:
                    bg, fg = (52, 58, 78), C_DIM
                if b.collidepoint(m):
                    bg = tuple(min(255, v + 30) for v in bg)
                    hov = (t, b)
                ui.chunky(s, b, bg, radius=9, depth=3)
                ui.card_picture(s, (b.x + 4, b.y + 4, 62, b.h - 8), f"tech/{tid}.jpg")
                for li, line in enumerate(ui.wrap(t["name"], 13, b.w - 76, bold=True)[:2]):
                    ui.draw_text(s, line, (b.x + 70, b.y + 4 + li * 16), 13, fg, bold=True)
                mark = str(t["year"])
                ui.draw_text(s, mark, (b.right - 6, b.bottom - 3), 12, C_TEXT, anchor="bottomright", bold=True,
                             shadow=True)
                if tid in active:
                    ui.bar(s, (b.x + 70, b.bottom - 9, b.w - 110, 5),
                           active[tid] / research_days(t, g.date.year, rb), (130, 220, 255))
                if c.can_research(tid):
                    self.hot(b, lambda tid=tid: self._research_start(tid))
        if hov:
            self._tech_card(s, hov[0], hov[1], c, rb)

    def _tech_card(self, s, t, anchor, c, rb):
        g = self.game
        w, h = 360, 400
        x = anchor.right + 8 if anchor.right + 8 + w < SCREEN_W else anchor.x - w - 8
        y = min(max(TOP_H + 4, anchor.y - 60), SCREEN_H - h - 8)
        card = pygame.Rect(x, y, w, h)
        ui.panel(s, card, alpha=250)
        ui.card_picture(s, (x + 20, y + 16, 320, 200), f"tech/{t['id']}.jpg")
        ui.draw_text(s, t["name"], (x + 20, y + 226), 20, C_GOLD, bold=True, shadow=True)
        yy = y + 256
        for line in ui.wrap(DESC.get(t["id"], ""), 15, w - 40)[:3]:
            ui.draw_text(s, line, (x + 20, yy), 15)
            yy += 20
        yy += 6
        for k2, v in t["eff"].items():
            txt = f"+{v * 100:.0f}% {EFF.get(k2, k2)}" if k2 != "org" else f"+{v} {EFF[k2]}"
            ui.draw_text(s, "» " + txt, (x + 20, yy), 14, C_GOOD, bold=True)
            yy += 19
        for u in t["unlock"]:
            ui.draw_text(s, ("» Новое войско: " + (LAND[u]["name"] if u in LAND else NAVAL[u]["name"]))
                         if u not in STRIKE else f"» Открывает: {STRIKE[u]['name']} (окно вражеской провинции)",
                         (x + 20, yy), 14, C_GOLD, bold=True)
            yy += 19
        days = int(research_days(t, g.date.year, rb))
        status = ("Уже изучено!" if t["id"] in c.techs else
                  f"Нажми, чтобы изучать · {days} дн." if c.can_research(t["id"]) else
                  "Сначала изучи технологию выше" if t["req"] and t["req"] not in c.techs else f"{days} дн.")
        col = C_GOOD if t["id"] in c.techs else C_TEXT
        ui.draw_text(s, f"{t['year']} год · {status}", (x + 20, card.bottom - 30), 14, col, bold=True)
        if t["year"] > g.date.year and t["id"] not in c.techs:
            ui.draw_text(s, "Из будущего — изучать дольше", (x + 20, card.bottom - 50), 13, C_BAD)

    def _research_start(self, tid):
        if not self.act(self.me.start_research, tid):
            self._toast("Нет свободного слота исследований", C_BAD)

    def _build(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 500, "Строительство")
        ui.draw_text(s, f"Гражданских фабрик: {c.civ} · проектов одновременно: {max(1, -(-c.civ // CIV_PER_PROJECT))}",
                     (rect.x + 16, rect.y + 48), 15, C_DIM)
        y = rect.y + 78
        sp = self.sel_prov
        own_sel = sp is not None and sp < g.world.n_land and g.owner[sp] == c.idx and g.controller[sp] == c.idx
        for kind in ("civ", "mil", "dock", "fort", "city", "silo"):
            b = BUILD[kind]
            speed = min(CIV_PER_PROJECT, max(1, c.civ)) * max(0.1, 1 + c.bonus.get("civ_out", 0))
            days = int(b["cost"] / speed)
            enabled = kind not in ("fort", "city", "silo") or own_sel
            if kind == "silo" and not c.has_unit("missile"):
                enabled = False
            label = f"{b['name']}  ·  ~{days} дн.  ·  {b['money']} $"
            tip = b["desc"] + f"\nЦена: {b['money']} $ — сразу при заказе (отмена — деньги назад)"
            if kind in ("fort", "city", "silo"):
                tip += "\nСначала выберите свою провинцию на карте"
                if own_sel:
                    lv, mx = {"fort": (g.fort[sp], 5), "city": (g.city[sp], CITY_MAX), "silo": (g.silo[sp], 1)}[kind]
                    label = f"{b['name']}: {self.prov_name(sp)} ({lv}/{mx}) · {b['money']} $"
            self.btn(s, (rect.x + 16, y, rect.w - 32, 42), label,
                     lambda k=kind: self.act(g.queue_build, c, k, self.sel_prov) or self._toast(
                         "Не хватает денег" if c.money < BUILD[k]["money"] else "Негде строить", C_BAD),
                     size=15, enabled=enabled, tooltip=tip)
            y += 50
        y += 10
        ui.draw_text(s, "ОЧЕРЕДЬ", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 28
        for i, item in enumerate(c.construction[self.scroll // 40:]):
            if y > rect.bottom - 50:
                break
            b = BUILD[item["kind"]]
            working = i + self.scroll // 40 < max(1, -(-c.civ // CIV_PER_PROJECT))
            wait = item["progress"] >= b["cost"] and "paid" not in item and c.money < b["money"]
            ui.draw_text(s, f"{b['name']} — {self.prov_name(item['prov'])}" + ("  · ждёт денег!" if wait else ""),
                         (rect.x + 16, y), 14, C_BAD if wait else C_TEXT if working else C_DIM)
            ui.bar(s, (rect.x + 16, y + 22, rect.w - 70, 6), item["progress"] / b["cost"], (200, 170, 90))
            self.btn(s, (rect.right - 44, y + 2, 26, 24), "×", lambda it=item: self.act(g.cancel, c, c.construction, it), size=12)
            y += 40

    def _army(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 560, "Армия")
        lines = -(-c.mil // MIL_PER_LINE) if c.mil else 0
        ui.draw_text(s, f"Военных заводов: {c.mil} · линий: {lines} · дивизий: {len(g.by_owner.get(c.tag, ()))}"
                        f" · люди: {fmt_people(c.manpower)}", (rect.x + 16, rect.y + 48), 14, C_DIM)
        y = rect.y + 76
        shift = pygame.key.get_mods() & pygame.KMOD_SHIFT
        for ut, u in LAND.items():
            box = pygame.Rect(rect.x + 16, y, rect.w - 32, 60)
            ui.chunky(s, box, C_PANEL2, radius=10, depth=3)
            have = c.has_unit(ut)
            st = c.stats(ut)
            ui.card_picture(s, (box.x + 5, box.y + 5, 74, 50), f"tech/{UNIT_INFO[ut][1]}.jpg")
            ui.draw_text(s, u["name"] + " дивизия", (box.x + 88, box.y + 3), 16, C_TEXT if have else C_DIM,
                         bold=True)
            ui.draw_text(s, UNIT_INFO[ut][0], (box.x + 88, box.y + 23), 12, C_TEXT if have else C_DIM)
            if have:
                ui.draw_text(s, f"Атака {st['sa']:.0f}/{st['ha']:.0f} · Защита {st['df']:.0f} · Броня "
                                f"{st['armor']:.0f} · {st['speed']:.0f} км/ч",
                             (box.x + 88, box.y + 40), 12, C_DIM)
            else:
                ui.draw_text(s, f"Нужна технология: {TECHS[UNLOCK[ut]]['name']}", (box.x + 88, box.y + 40), 12,
                             C_BAD)
            ui.draw_text(s, f"{u['cost']} ПП · {u['mp']} тыс. · {unit_price(ut)} $", (box.right - 100, box.y + 6), 13,
                         C_DIM, anchor="topright")
            self.btn(s, (box.right - 86, box.y + 14, 76, 32), "+5" if shift else "+1",
                     lambda ut=ut: self._queue_unit(ut), size=16, bold=True, enabled=have,
                     tooltip="Добавить в производство (Shift — пять)")
            y += 66
        y += 6
        ui.draw_text(s, "ПРОИЗВОДСТВО", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 28
        for i, item in enumerate(c.production[self.scroll // 36:]):
            if y > rect.bottom - 40:
                break
            u = LAND[item["utype"]]
            wait = item["progress"] >= u["cost"] and (c.manpower < u["mp"] or "paid" not in item
                                                      and c.money < unit_price(item["utype"]))
            buyer = item.get("buyer")
            if buyer:
                wait = False
            label = u["name"] + " дивизия" + (f"  → на продажу: {g.countries[buyer].name}" if buyer else "")
            ui.draw_text(s, label + ("  · ждёт денег/людей" if wait else ""), (rect.x + 16, y), 14,
                         C_BAD if wait else C_TEXT if i + self.scroll // 36 < lines else C_DIM)
            ui.bar(s, (rect.x + 16, y + 20, rect.w - 70, 6), item["progress"] / u["cost"], (200, 120, 90))
            self.btn(s, (rect.right - 44, y + 2, 26, 24), "×", lambda it=item: self.act(g.cancel, c, c.production, it), size=12)
            y += 36
        ui.draw_text(s, "Рамка ЛКМ — выделить · ПКМ — приказ · Del — стоп", (rect.x + 16, rect.bottom - 26), 13,
                     C_DIM)
        on = g.auto_on(g.player)
        self.btn(s, (rect.right - 190, rect.y + 6, 150, 28), f"Автофронт: {'ВКЛ' if on else 'ВЫКЛ'}",
                 lambda: self.act(g.set_auto_front, g.player, not on), size=13,
                 tooltip="ИИ сам ведёт ваши простаивающие дивизии на фронт и в атаки.\n"
                         "Ваши приказы всегда важнее. Выключите для полного контроля.")

    def _generals(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 560, "Генералы")
        gens = generals.of_country(g, c.tag)
        nsel = len(self.sel_divs)
        for i, line in enumerate(ui.wrap(f"Генерал командует до {generals.MAX_DIVS} дивизий и даёт им бонусы. С боями "
                                         "растёт его уровень. Выделите дивизии рамкой на карте и нажмите «Дать».",
                                         14, rect.w - 32)[:3]):
            ui.draw_text(s, line, (rect.x + 16, rect.y + 46 + i * 19), 14, C_DIM)
        y = rect.y + 110
        for gen in gens[self.scroll // 96:]:
            if y > rect.bottom - 120:
                break
            box = pygame.Rect(rect.x + 16, y, rect.w - 32, 88)
            ui.chunky(s, box, C_PANEL2, radius=10, depth=3)
            ui.draw_text(s, gen["name"], (box.x + 12, box.y + 6), 18, C_TEXT, bold=True)
            ts = generals.traits(gen)
            tline = f"{generals.TRAITS[ts[0]][0]}: {generals.TRAITS[ts[0]][1]}" if len(ts) == 1 else \
                " · ".join(generals.TRAITS[t][0] for t in ts)
            ui.draw_text(s, tline, (box.x + 12, box.y + 32), 13, C_GOLD)
            self._tips.append((pygame.Rect(box.x, box.y + 30, box.w - 160, 20),
                               "\n".join(f"{generals.TRAITS[t][0]}: {generals.TRAITS[t][1]}" for t in ts)
                               + f"\nНовые умения — на уровнях {generals.LEARN_AT[0]} и {generals.LEARN_AT[1]}"))
            n = generals.count(g, gen["id"])
            ui.draw_text(s, f"Уровень {gen['skill']}/5 (+{4 * gen['skill']}% атаки и защиты) · дивизий {n}/"
                            f"{generals.MAX_DIVS}", (box.x + 12, box.y + 52), 13, C_DIM)
            if gen["skill"] < 5:
                ui.bar(s, (box.x + 12, box.y + 74, 220, 6), gen["xp"] / (generals.XP_PER_LEVEL * gen["skill"]),
                       (255, 204, 64))
            bx = box.right - 150
            self.btn(s, (bx, box.y + 6, 140, 24), f"Дать ({nsel})",
                     lambda gid=gen["id"]: self._give(gid), size=13, enabled=nsel > 0,
                     tooltip="Отдать генералу выделенные дивизии")
            self.btn(s, (bx, box.y + 33, 140, 24), "Выделить его",
                     lambda gid=gen["id"]: self._select_gen(gid), size=13, enabled=n > 0)
            self.btn(s, (bx, box.y + 60, 140, 24), "Снять всех",
                     lambda gid=gen["id"]: self.act(generals.release, g, gid), size=13, enabled=n > 0)
            y += 96
        free = sum(1 for d in g.by_owner.get(c.tag, ()) if d.general is None and d.id in g.divisions)
        ui.draw_text(s, f"Дивизий без генерала: {free}", (rect.x + 16, rect.bottom - 104), 15,
                     C_BAD if free else C_GOOD)
        self.btn(s, (rect.x + 16, rect.bottom - 76, 260, 40), f"Нанять ({generals.HIRE_MP} тыс. людей)",
                 lambda: self._ask(self.act(generals.hire, g, c)), size=14, accent=C_GREEN,
                 enabled=len(gens) < generals.MAX_GENERALS)
        self.btn(s, (rect.x + 286, rect.bottom - 76, 258, 40), "Раздать всем свободным",
                 lambda: self.act(generals.auto_assign, g, c), size=14, tooltip="Генералы сами заберут дивизии без командира")

    def _nations(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 560, "Формирование наций")
        for i, line in enumerate(ui.wrap(f"Захватите {formables.NEED:.0%} земель — и ваша страна станет великой "
                                         "державой: новое имя, бонусы, а захваченное станет вашим навсегда.",
                                         14, rect.w - 32)[:3]):
            ui.draw_text(s, line, (rect.x + 16, rect.y + 46 + i * 19), 14, C_DIM)
        y = rect.y + 104
        mine = formables.available(g, c.tag)
        done = formables.formed(g)
        if not mine:
            ui.draw_text(s, "Вашей стране сейчас нечего формировать.", (rect.x + 16, y), 15, C_TEXT)
            y += 30
        for fid in mine:
            if y > rect.bottom - 110:
                break
            name, _, lands, eff, desc = formables.FORMABLES[fid]
            box = pygame.Rect(rect.x + 16, y, rect.w - 32, 118)
            ui.chunky(s, box, C_PANEL2, radius=10, depth=3)
            ui.draw_text(s, name, (box.x + 12, box.y + 6), 19, C_GOLD, bold=True)
            ui.draw_text(s, desc, (box.x + 12, box.y + 34), 13, C_TEXT)
            bon = ", ".join(f"{EFF.get(k, k)} {v:+.0%}" if k != "org" else f"{EFF[k]} {v:+d}" for k, v in eff.items())
            ui.draw_text(s, "Бонус: " + bon, (box.x + 12, box.y + 54), 13, C_GOOD)
            pr = formables.progress(g, c.tag, fid)
            ui.bar(s, (box.x + 12, box.y + 80, 250, 10), min(1.0, pr / formables.NEED), C_GOLD)
            ui.draw_text(s, f"Земли: {pr:.0%} из {formables.NEED:.0%}", (box.x + 12, box.y + 94), 13, C_DIM)
            self.btn(s, (box.right - 168, box.y + 8, 156, 32), "Скрыть" if self.show_form == fid else "Показать",
                     lambda f=fid: self._show_form(f), size=14,
                     tooltip="Красным на карте — земли, которые ещё нужно захватить")
            can = formables.can_form(g, c.tag, fid)
            self.btn(s, (box.right - 168, box.y + 46, 156, 40), "Сформировать!", lambda f=fid: self._form(f),
                     size=15, bold=True, accent=C_GREEN, enabled=can)
            y += 126
        if done:
            y += 6
            ui.draw_text(s, "УЖЕ СФОРМИРОВАНЫ", (rect.x + 16, y), 15, C_GOLD, bold=True)
            y += 24
            for fid, tag in done.items():
                if y > rect.bottom - 26:
                    break
                ui.draw_text(s, f"{formables.FORMABLES[fid][0]} — {g.countries[tag].name}", (rect.x + 16, y), 14)
                y += 22

    def _show_form(self, fid):
        self.show_form = None if self.show_form == fid else fid
        if self.show_form:
            W, provs = self.app.world, formables.region(self.game, fid)
            if len(provs):
                self.app.renderer.center_on(float(W.cx[provs].mean()), float(W.cy[provs].mean()))

    def _form(self, fid):
        self._ask(formables.form(self.game, self.game.player, fid))
        self.show_form = None

    def _form_overlay(self, s):
        g = self.game
        provs = formables.region(g, self.show_form)
        missing = provs[g.controller[provs] != self.me.idx]
        self.app.renderer.draw_regions(s, missing.tolist(), (255, 60, 50), 110)

    def _give(self, gid):
        n = self.act(generals.assign, self.game, gid, sorted(self.sel_divs))
        self._toast(f"Генералу передано дивизий: {n}" if n else "Мест нет или дивизии уже у него",
                    C_GOOD if n else C_BAD)

    def _select_gen(self, gid):
        self.sel_divs = {d.id for d in self.game.divisions.values() if d.general == gid}
        self.panel = None

    def _queue_unit(self, ut):
        n = 5 if pygame.key.get_mods() & pygame.KMOD_SHIFT else 1
        for _ in range(n):
            if not self.act(self.game.order, self.me, self.me.production, {"utype": ut, "progress": 0.0}, unit_price(ut)):
                self._toast(f"Не хватает денег: дивизия стоит {unit_price(ut)} $", C_BAD)
                break

    def _navy(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 520, "Флот")
        ui.draw_text(s, f"Верфей: {c.dock} · стапелей: {-(-c.dock // DOCK_PER_SHIP) if c.dock else 0}",
                     (rect.x + 16, rect.y + 48), 14, C_DIM)
        y = rect.y + 74
        for st in SHIP_ORDER:
            sh = NAVAL[st]
            have = c.has_unit(st)
            ss = c.sstats(st)
            box = pygame.Rect(rect.x + 16, y, rect.w - 32, 44)
            pygame.draw.rect(s, C_PANEL2, box, border_radius=3)
            ui.draw_text(s, sh["name"], (box.x + 10, box.y + 4), 15, C_TEXT if have else C_DIM, bold=True)
            ui.draw_text(s, f"Атака {ss['atk']:.0f} · Прочность {ss['hp']:.0f} · {sh['speed']} км/ч · {sh['cost']} ПП · "
                         f"{ship_price(st)} $"
                         if have else f"Нужна: {TECHS[UNLOCK[st]]['name']}", (box.x + 10, box.y + 24), 12,
                         C_DIM if have else C_BAD)
            self.btn(s, (box.right - 70, box.y + 8, 60, 28), "+1",
                     lambda st=st: self.act(g.order, c, c.shipyard, {"stype": st, "progress": 0.0}, ship_price(st))
                     or self._toast(f"Не хватает денег: {ship_price(st)} $", C_BAD), size=15, bold=True,
                     enabled=have and c.dock > 0)
            y += 50
        y += 6
        ui.draw_text(s, "НА СТАПЕЛЯХ", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 26
        for item in c.shipyard[:6]:
            sh = NAVAL[item["stype"]]
            ui.draw_text(s, sh["name"], (rect.x + 16, y), 14)
            ui.bar(s, (rect.x + 140, y + 6, rect.w - 200, 6), item["progress"] / sh["cost"], (90, 150, 220))
            self.btn(s, (rect.right - 44, y, 26, 22), "×", lambda it=item: self.act(g.cancel, c, c.shipyard, it), size=12)
            y += 28
        y += 8
        ui.draw_text(s, "ФЛОТЫ (клик — выбрать, ПКМ по морю — плыть)", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 26
        for f in [f for f in g.fleets.values() if f.owner == c.tag]:
            if y > rect.bottom - 30:
                break
            counts = {}
            for sh in f.ships:
                counts[sh.stype] = counts.get(sh.stype, 0) + 1
            txt = ", ".join(f"{NAVAL[k]['name']} ×{v}" for k, v in counts.items())
            b = self.btn(s, (rect.x + 16, y, rect.w - 32, 30), txt[:60], lambda f=f: self._select_fleet(f), size=13)
            b.active = f.id == self.sel_fleet
            b.draw(s, pygame.mouse.get_pos())
            y += 34

    def _select_fleet(self, f):
        W = self.app.world
        self.sel_fleet, self.sel_divs, self.sel_prov = f.id, set(), None
        self.app.renderer.center_on(float(W.cx[f.zone]), float(W.cy[f.zone]))

    def _diplo(self, s):
        g, c = self.game, self.me
        rect = self._panel(s, 560, "Дипломатия")
        y = rect.y + 50
        t = self.diplo_target if self.diplo_target in g.countries and g.countries[self.diplo_target].alive else None
        if t and t != c.tag:
            tc = g.countries[t]
            rel_img, lname = ui.leader(t)
            if ui.rounded_picture(rel_img, (60, 80)) is not None:
                ui.card_picture(s, (rect.x + 16, y, 60, 80), rel_img)
                pygame.draw.rect(s, C_GOLD, (rect.x + 14, y - 2, 64, 84), 2, border_radius=10)
                ui.flag(s, (rect.x + 90, y + 4, 42, 28), tc.color, t)
                ui.draw_text(s, tc.name, (rect.x + 140, y + 4), 20, bold=True)
                ui.draw_text(s, f"Лидер: {lname}", (rect.x + 90, y + 38), 14, C_GOLD, bold=True)
                y += 30
            else:
                ui.flag(s, (rect.x + 16, y, 78, 52), tc.color, t)
                ui.draw_text(s, tc.name, (rect.x + 106, y), 20, bold=True)
            if g.at_war(c.tag, t):
                rel, col = "ВОЙНА", C_BAD
            elif g.allied(c.tag, t):
                rel, col = "Союзник", C_GOOD
            else:
                rel, col = "Нейтралитет", C_DIM
            ui.draw_text(s, f"{rel} · {tc.faction or 'без фракции'} · дивизий {self._ndiv(t)}",
                         (rect.x + 106, y + 30), 14, col)
            if tc.overlord:
                ui.draw_text(s, f"Марионетка: {g.countries[tc.overlord].name}", (rect.x + 106, y + 50), 13, C_GOLD)
                y += 16
            y += 66
            if c.overlord:
                ui.draw_text(s, f"Вы — марионетка «{g.countries[c.overlord].name}».", (rect.x + 16, y), 15, C_GOLD)
                ui.draw_text(s, "Войну и мир решает хозяин, вы воюете вместе с ним.", (rect.x + 16, y + 20), 13, C_DIM)
            elif g.at_war(c.tag, t):
                self.btn(s, (rect.x + 16, y, 250, 36), "Предложить мир", lambda: self._peace(t), size=15,
                         tooltip=f"Ваш контроль: {g.war_score(c.tag):.0%}, их: {g.war_score(g.boss(t)):.0%}\n"
                                 "Проигрывающий соглашается охотнее")
                self.btn(s, (rect.x + 276, y, 250, 36), "Призвать союзников", lambda: self._call_allies(t), size=15,
                         accent=C_GREEN, tooltip="Союзники по фракции и альянсам могут вступить в войну.\n"
                                                 "Всё, что они захватят у врага, станет вашим")
            elif not g.allied(c.tag, t):
                if self.confirm_war > 0:
                    self.btn(s, (rect.x + 16, y, 300, 36), "Точно? Объявить войну!", lambda: self._war(t), size=15,
                             bold=True)
                else:
                    self.btn(s, (rect.x + 16, y, 250, 36), "Объявить войну",
                             lambda: setattr(self, "confirm_war", 3.0), size=15,
                             tooltip="Их альянсы помогут им почти всегда.\n"
                                     "Своих союзников потом зовите кнопкой «Призвать союзников»")
            y += 50
            if not c.overlord and not tc.overlord and not g.at_war(c.tag, t):
                y = self._requests(s, rect, y, c, tc)
        else:
            ui.draw_text(s, "Кликните по стране на карте или в списке ниже", (rect.x + 16, y), 15, C_DIM)
            y += 34
        pygame.draw.line(s, C_BORDER, (rect.x + 12, y), (rect.right - 12, y))
        y += 10
        ui.draw_text(s, "ФРАКЦИИ", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 26
        for name, f in g.factions.items():
            pygame.draw.rect(s, f["color"], (rect.x + 16, y + 6, 14, 14))
            ui.draw_text(s, f"{name} ({len(f['members'])})", (rect.x + 38, y + 2), 15)
            if c.overlord:
                pass
            elif c.faction == name:
                self.btn(s, (rect.right - 130, y, 110, 28), "Выйти", lambda: self.act(g.leave_faction, c.tag), size=13)
            else:
                can = not any(g.at_war(c.tag, mm) for mm in f["members"]) and bool(f["members"])
                self.btn(s, (rect.right - 130, y, 110, 28), "Вступить", lambda n=name: self.act(g.join_faction, c.tag, n),
                         size=13, enabled=can, tooltip="Нельзя, если воюете с членом фракции" if not can else None)
            y += 34
        y += 6
        wars = sorted(g.enemies[c.tag])
        ui.draw_text(s, f"ВОЙНЫ ({len(wars)})", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 24
        if wars:
            txt = ", ".join(g.countries[w].name for w in wars)
            for line in ui.wrap(txt, 13, rect.w - 32)[:3]:
                ui.draw_text(s, line, (rect.x + 16, y), 13, C_BAD)
                y += 18
        else:
            ui.draw_text(s, "Мир", (rect.x + 16, y), 13, C_GOOD)
            y += 18
        y += 10
        ui.draw_text(s, "СТРАНЫ МИРА", (rect.x + 16, y), 15, C_GOLD, bold=True)
        y += 24
        alive = sorted((cc for cc in g.countries.values() if cc.alive and cc.tag != c.tag),
                       key=lambda cc: -len(g.by_owner.get(cc.tag, ())))
        for cc in alive[self.scroll // 26:]:
            if y > rect.bottom - 30:
                break
            row = pygame.Rect(rect.x + 16, y, rect.w - 32, 24)
            if row.collidepoint(pygame.mouse.get_pos()) or cc.tag == t:
                pygame.draw.rect(s, C_PANEL2, row)
            ui.flag(s, (row.x + 2, row.y + 4, 24, 16), cc.color, cc.tag)
            col = C_BAD if g.at_war(c.tag, cc.tag) else C_GOOD if g.allied(c.tag, cc.tag) else C_TEXT
            ui.draw_text(s, cc.name, (row.x + 34, row.y + 3), 14, col)
            ui.draw_text(s, self._ndiv(cc.tag), (row.right - 6, row.y + 3), 14, C_DIM,
                         anchor="topright")
            self.hot(row, lambda tt=cc.tag: setattr(self, "diplo_target", tt))
            y += 26

    def _ndiv(self, t):
        g = self.game
        if g.difficulty == "hardcore" and not g.allied(g.player, t):
            return "?"
        return str(len(g.by_owner.get(t, ())))

    def _requests(self, s, rect, y, c, tc):
        g = self.game
        x = rect.x + 16
        if frozenset((c.tag, tc.tag)) in g.alliances:
            self.btn(s, (x, y, 250, 34), "Разорвать альянс", lambda: self.act(g.break_alliance, c.tag, tc.tag), size=14,
                     accent=C_RED)
        elif not g.allied(c.tag, tc.tag):
            self.btn(s, (x, y, 250, 34), "Предложить альянс", lambda: self._ask(self.act(g.propose_alliance, c.tag, tc.tag)),
                     size=14, accent=C_GREEN,
                     tooltip="Альянс: вы не нападаете друг на друга,\nпомогаете в обороне и можете ходить\n"
                             "через земли друг друга")
        human = g.human(tc.tag)
        if human:
            ui.draw_text(s, "Живой игрок — решает сам", (x + 262, y + 9), 15, C_GOOD, bold=True)
        y += 44
        ui.draw_text(s, "ПОПРОСИТЬ / ПОДАРИТЬ", (x, y), 15, C_GOLD, bold=True)
        ui.draw_text(s, "Shift + −/+ — шаг ×10", (x + 196, y + 2), 12, C_DIM)
        y += 24
        war = g.at_war(c.tag, tc.tag)
        have = {"money": (tc.money, c.money), "mp": (tc.manpower, c.manpower), "civ": (tc.civ, c.civ),
                "div": (len(g._spare_divs(tc.tag)), len(g._spare_divs(c.tag)))}
        for key, label, step in (("money", "Деньги, $", 50), ("mp", "Люди, тыс.", 10), ("civ", "Фабрики", 1),
                                 ("div", "Дивизии", 1)):
            self._amount_row(s, x, y, key, label, step, f"у них {int(have[key][0])} · у вас {int(have[key][1])}")
            v = self.req[key]
            self.btn(s, (x + 290, y + 2, 112, 32), "Попросить",
                     lambda k=key, a=v: self._ask(self.act(g.request, c.tag, tc.tag, k, a)), size=14,
                     accent=C_GREEN, enabled=not war,
                     tooltip=None if human else "ИИ: сильным и друзьям отказывает реже.\nОдин запрос в 30 дней.")
            if key != "civ":
                self.btn(s, (x + 410, y + 2, 112, 32), "Подарить",
                         lambda k=key, a=v: self._ask(self.act(g.gift, c.tag, tc.tag, k, a)), size=14, enabled=not war)
            y += 42
        self.btn(s, (x, y, 522, 34), "Попросить провинции — выбрать на карте…", lambda: self._start_pick(tc.tag),
                 size=14, accent=C_GREEN, enabled=not war)
        y += 46
        if not war:
            n = self.req["arms"]
            self._amount_row(s, x, y, "arms", "Продать оружие", 1, "оплата при поставке")
            y += 40
            types = [u for u in ("infantry", "artillery", "anti_tank", "tank") if c.has_unit(u)]
            bw = (rect.w - 32 - 8 * (len(types) - 1)) // max(1, len(types))
            for i, ut in enumerate(types):
                pay = 2 * unit_price(ut) * n
                self.btn(s, (x + i * (bw + 8), y, bw, 34), f"{LAND[ut]['short']}: +{pay} $",
                         lambda u=ut: self._ask(self.act(g.sell_arms, c.tag, tc.tag, u, n)), size=13,
                         tooltip=f"Ваши военные заводы сделают {n} дивизий оружия ({LAND[ut]['name'].lower()}),\n"
                                 f"{tc.name} получит войска и заплатит {pay} $ при поставке.\n"
                                 "Вдвое дороже себестоимости. Охотнее покупают, когда воюют.")
            y += 44
        return y

    def _amount_row(self, s, x, y, key, label, step, sub):
        def change(d):
            k = 10 if pygame.key.get_mods() & pygame.KMOD_SHIFT else 1
            self.req[key] = max(step, min(10 ** 7, self.req[key] + d * step * k))
        ui.draw_text(s, label, (x, y), 15, bold=True)
        ui.draw_text(s, sub, (x, y + 20), 12, C_DIM)
        self.btn(s, (x + 140, y + 2, 32, 32), "−", lambda: change(-1), size=16)
        ui.draw_text(s, f"{self.req[key]:,}".replace(",", " "), (x + 213, y + 18), 17, bold=True, anchor="center")
        self.btn(s, (x + 254, y + 2, 32, 32), "+", lambda: change(1), size=16)

    def _start_pick(self, tag):
        g = self.game
        self.pick = {"target": tag, "provs": set()}
        self.panel = None
        border = g.border_provinces(g.player, tag)
        W = self.app.world
        p = border[0] if border else g.countries[tag].capital
        self.app.renderer.center_on(float(W.cx[p]), float(W.cy[p]), zoom=max(self.app.renderer.zoom, 2.0))
        self._toast(f"Кликайте по провинциям: {g.countries[tag].name}", C_GOLD)

    def _pick_bar(self, s):
        g, pk = self.game, self.pick
        r = self.app.renderer
        for p in pk["provs"]:
            r._draw_outline(s, p, (90, 240, 120), 130)
        tc = g.countries[pk["target"]]
        rect = pygame.Rect(SCREEN_W // 2 - 360, SCREEN_H - 120, 720, 108)
        ui.panel(s, rect, alpha=248)
        self._block.append(rect)
        ui.flag(s, (rect.x + 16, rect.y + 14, 48, 32), tc.color, tc.tag)
        ui.draw_text(s, f"Запрос провинций у: {tc.name}", (rect.x + 76, rect.y + 10), 18, C_GOLD, bold=True)
        chance = "решает игрок" if g.human(tc.tag) else f"шанс согласия ~{g.prov_chance(g.player, tc.tag, list(pk['provs'])):.0%}"
        ui.draw_text(s, f"Выбрано: {len(pk['provs'])} · {chance} · клик — выбрать/убрать",
                     (rect.x + 76, rect.y + 36), 14, C_TEXT)
        self.btn(s, (rect.x + 16, rect.y + 62, 330, 36), "Отправить запрос", self._send_pick, size=16,
                 accent=C_GREEN, enabled=bool(pk["provs"]))
        self.btn(s, (rect.x + 360, rect.y + 62, 344, 36), "Отмена", lambda: setattr(self, "pick", None), size=16,
                 accent=C_RED)

    def _send_pick(self):
        g, pk = self.game, self.pick
        self._ask(self.act(g.request, g.player, pk["target"], "prov", 0, provs=sorted(pk["provs"])))
        self.pick = None

    def _ask(self, res):
        ok, text = res
        self._toast(text, C_GOOD if ok else C_BAD)

    def _war(self, t):
        self.confirm_war = 0
        self.act(self.game.declare_war, self.game.player, t, call_chance=0.3, att_chance=0.0)

    def _peace(self, t):
        res = self.act(self.game.offer_peace, self.game.player, t)
        if isinstance(res, tuple):
            self._ask(res)
        elif self.game.human(self.game.boss(t)):
            self._toast("Предложение мира отправлено — ждём ответа", C_GOLD)

    def _call_allies(self, t):
        ok, text = self.act(self.game.call_allies, self.game.player, t)
        self._toast(text, C_GOOD if ok else C_BAD)

    def _info(self, s):
        rect = pygame.Rect(SCREEN_W // 2 - 300, SCREEN_H - 150, 600, 140)
        if self.sel_divs:
            rect = pygame.Rect(SCREEN_W // 2 - 300, SCREEN_H - 196, 600, 186)
            ui.panel(s, rect, alpha=240)
            self._block.append(rect)
            self._info_divs(s, rect)
        elif self.sel_fleet is not None:
            ui.panel(s, rect, alpha=240)
            self._block.append(rect)
            self._info_fleet(s, rect)
        elif self.sel_prov is not None:
            ui.panel(s, rect, alpha=240)
            self._block.append(rect)
            self._info_prov(s, rect)

    def _info_divs(self, s, rect):
        g = self.game
        W = self.app.world
        ds = [g.divisions[i] for i in self.sel_divs]
        c = self.me
        if len(ds) == 1:
            d = ds[0]
            st = c.stats(d.utype)
            ui.draw_text(s, LAND[d.utype]["name"] + " дивизия", (rect.x + 16, rect.y + 10), 19, bold=True)
            if d.attacking is not None:
                state = f"Атакует: {self.prov_name(d.attacking)}"
            elif d.path:
                state = f"Марш → {self.prov_name(d.path[-1])} ({len(d.path)} кл.)"
            elif d.prov >= W.n_land:
                state = "На транспортах в море"
            else:
                state = f"Оборона: {self.prov_name(d.prov)} · {TERRAIN[W.terrain[d.prov]][0]}"
            ui.draw_text(s, state, (rect.x + 16, rect.y + 38), 15, C_GOLD)
            gen = generals.get(g, d)
            ui.draw_text(s, f"Генерал: {gen['name']} (ур. {gen['skill']})" if gen else "Без генерала (вкладка L)",
                         (rect.x + 400, rect.y + 90), 13, C_GOLD if gen else C_DIM)
            ui.draw_text(s, f"Атака {st['sa']:.0f}/{st['ha']:.0f} · Защита {st['df']:.0f} · Броня {st['armor']:.0f}"
                            f" · Пробитие {st['pierce']:.0f} · {st['speed']:.0f} км/ч", (rect.x + 16, rect.y + 62), 14,
                         C_DIM)
            rk = rank(d.xp)
            nxt = f" · до «{RANKS[rk + 1][1]}»: {int(RANKS[rk + 1][0] - d.xp)} ч боя" if rk < 3 else ""
            ui.draw_text(s, f"{RANKS[rk][1]} (+{RANKS[rk][2]:.0%}){nxt}", (rect.x + 400, rect.y + 110), 13,
                         C_GOLD if rk else C_DIM)
            ui.draw_text(s, "Сила", (rect.x + 16, rect.y + 88), 13, C_DIM)
            ui.bar(s, (rect.x + 90, rect.y + 93, 300, 8), d.hp / st["hp"], (90, 200, 90))
            ui.draw_text(s, "Организация", (rect.x + 16, rect.y + 108), 13, C_DIM)
            ui.bar(s, (rect.x + 110, rect.y + 113, 280, 8), d.org / st["org"], (230, 200, 60))
        else:
            counts = {}
            for d in ds:
                counts[d.utype] = counts.get(d.utype, 0) + 1
            ui.draw_text(s, f"Выбрано дивизий: {len(ds)}", (rect.x + 16, rect.y + 10), 19, bold=True)
            txt = ", ".join(f"{LAND[k]['short']} ×{v}" for k, v in counts.items())
            ui.draw_text(s, txt, (rect.x + 16, rect.y + 40), 15, C_TEXT)
            vets = sum(1 for d in ds if rank(d.xp) >= 2)
            if vets:
                ui.draw_text(s, f"Ветеранов и элиты: {vets}", (rect.x + 400, rect.y + 110), 13, C_GOLD)
            no_gen = sum(1 for d in ds if d.general is None)
            if no_gen:
                ui.draw_text(s, f"Без генерала: {no_gen} (вкладка L)", (rect.x + 400, rect.y + 90), 13, C_DIM)
            org = sum(d.org / c.stats(d.utype)["org"] for d in ds) / len(ds)
            hp = sum(d.hp / c.stats(d.utype)["hp"] for d in ds) / len(ds)
            ui.draw_text(s, "Сила", (rect.x + 16, rect.y + 72), 13, C_DIM)
            ui.bar(s, (rect.x + 110, rect.y + 77, 280, 8), hp, (90, 200, 90))
            ui.draw_text(s, "Организация", (rect.x + 16, rect.y + 92), 13, C_DIM)
            ui.bar(s, (rect.x + 110, rect.y + 97, 280, 8), org, (230, 200, 60))
        ui.draw_text(s, "ПКМ — идти/атаковать (все встанут в одну клетку)", (rect.x + 16, rect.bottom - 22), 13, C_DIM)
        border = self._border()
        fronts = sorted((t for t in {g.boss(e) for e in g.enemies[c.tag]} if g.countries[t].alive),
                        key=lambda t: -sum(v for x, v in border.items() if g.boss(x) == t))
        t = self.diplo_target
        if t in g.countries and t not in fronts and not g.allied(c.tag, t) and g.countries[t].alive:
            fronts.insert(0, t)
        ui.draw_text(s, "Встать фронтом:", (rect.x + 16, rect.y + 134), 14, C_GOLD, bold=True)
        for i, t in enumerate(fronts[:3]):
            name = g.countries[t].name
            self.btn(s, (rect.x + 140 + i * 148, rect.y + 126, 140, 32), name if len(name) < 16 else name[:15] + "…",
                     lambda t=t: self._front(t), size=13, accent=C_RED if g.at_war(c.tag, t) else None,
                     tooltip=f"Выделенные дивизии равномерно встанут вдоль границы: {name}")
        if not fronts:
            ui.draw_text(s, "нет войн — выберите страну на карте", (rect.x + 140, rect.y + 135), 13, C_DIM)
        self.btn(s, (rect.right - 130, rect.y + 12, 110, 32), "Стоп", self._stop, size=15)
        self.btn(s, (rect.right - 130, rect.y + 52, 110, 32), "Снять выбор", lambda: setattr(self, "sel_divs", set()),
                 size=13)

    def _info_fleet(self, s, rect):
        g = self.game
        f = g.fleets[self.sel_fleet]
        c = self.me
        counts = {}
        for sh in f.ships:
            counts[sh.stype] = counts.get(sh.stype, 0) + 1
        ui.draw_text(s, f"Флот: {len(f.ships)} кораблей", (rect.x + 16, rect.y + 10), 19, bold=True)
        ui.draw_text(s, ", ".join(f"{NAVAL[k]['name']} ×{v}" for k, v in counts.items()), (rect.x + 16, rect.y + 40),
                     14)
        hp = sum(sh.hp for sh in f.ships) / max(1, sum(c.sstats(sh.stype)["hp"] for sh in f.ships))
        ui.draw_text(s, f"Боевая мощь {g.fleet_power(f):.0f}", (rect.x + 16, rect.y + 66), 14, C_GOLD)
        ui.draw_text(s, "Прочность", (rect.x + 16, rect.y + 90), 13, C_DIM)
        ui.bar(s, (rect.x + 100, rect.y + 95, 290, 8), hp, (90, 160, 230))
        ui.draw_text(s, "ПКМ по морской зоне — плыть. Ремонт — у своей верфи.", (rect.x + 16, rect.bottom - 22), 13,
                     C_DIM)
        home = g.naval_base(c)
        self.btn(s, (rect.right - 130, rect.y + 12, 110, 32), "Домой",
                 lambda: home is not None and self.act(g.order_fleet, f.id, home), size=15)
        self.btn(s, (rect.right - 130, rect.y + 52, 110, 32), "Стоп", self._stop, size=15)

    def _info_prov(self, s, rect):
        g = self.game
        W = self.app.world
        p = self.sel_prov
        c = self.me
        ui.draw_text(s, self.prov_name(p), (rect.x + 16, rect.y + 10), 19, bold=True)
        if p >= W.n_land:
            fl = [f for f in g.fleets.values() if f.zone == p and g.can_see(f.owner, p)]
            ui.draw_text(s, "Морская зона", (rect.x + 16, rect.y + 40), 15, C_DIM)
            for i, f in enumerate(fl[:3]):
                ui.draw_text(s, f"Флот: {g.countries[f.owner].name}, кораблей {len(f.ships)}",
                             (rect.x + 16, rect.y + 64 + i * 20), 14)
            return
        o, ct = g.countries[g.otag(p)], g.countries[g.ctag(p)]
        ui.flag(s, (rect.x + 16, rect.y + 40, 36, 24), ct.color, ct.tag)
        ui.draw_text(s, ct.name, (rect.x + 60, rect.y + 42), 15)
        if ct.tag != o.tag:
            ui.draw_text(s, f"Захвачена у: {o.name} — станет вашей навсегда после мира", (rect.x + 16, rect.y + 120),
                         14, C_GOLD)
        ui.draw_text(s, f"{TERRAIN[W.terrain[p]][0]} · Победные очки {g.vp[p]} · Фабрики {g.civ[p]} · "
                        f"Заводы {g.mil[p]} · Верфи {g.dock[p]} · Укрепления {g.fort[p]}/5", (rect.x + 16, rect.y + 74),
                     14, C_DIM)
        units = [g.divisions[i] for i in g.prov_units.get(p, ()) if g.can_see(g.divisions[i].owner, p)]
        if units:
            ui.draw_text(s, "Войска: " + ", ".join(f"{LAND[d.utype]['short']} ({g.countries[d.owner].name})"
                                                   for d in units[:3]), (rect.x + 16, rect.y + 98), 14)
        if o.tag == c.tag and ct.tag == c.tag:
            self.btn(s, (rect.right - 160, rect.y + 10, 140, 32), "Укрепить",
                     lambda: self.act(g.queue_build, c, "fort", p) or self._toast(
                         "Не хватает денег" if c.money < BUILD["fort"]["money"] else "Максимум укреплений", C_BAD),
                     size=14, tooltip="В очередь строительства: +12% защиты")
            if g.silo[p]:
                ready = g.silo_ready(c, p)
                self.btn(s, (rect.right - 340, rect.y + 46, 320, 26),
                         f"Ракетная база: выбрать цель · {STRIKE['missile']['price']} $" if ready
                         else "Ракетная база: перезарядка до завтра",
                         lambda: setattr(self, "aim", p), size=13, enabled=ready, accent=C_RED,
                         tooltip="Потом кликните по вражеской провинции в красном круге")
        elif o.tag != c.tag:
            self.btn(s, (rect.right - 160, rect.y + 10, 140, 32), "Дипломатия",
                     lambda: (setattr(self, "diplo_target", o.tag), setattr(self, "panel", "diplo")), size=14)
        if g.at_war(c.tag, ct.tag):
            st = STRIKE["fpv"]
            have = c.has_unit("fpv")
            tip = (f"Урон вражеским дивизиям здесь. До 3 вылетов в день. {st['price']} $" if have
                   else f"Нужна технология: {TECHS[UNLOCK['fpv']]['name']}")
            self.btn(s, (rect.right - 170, rect.y + 46, 160, 26), f"{st['short']} · {st['price']} $",
                     lambda: self._strike("fpv", p), size=13, enabled=have, accent=C_RED, tooltip=tip)

    def _strike(self, kind, p):
        ok, text = self.act(self.game.strike, self.me.tag, kind, p)
        self._toast(text, C_GOOD if ok else C_BAD)

    def _messages(self, s):
        msgs = list(self.game.messages)[-7:]
        if not msgs:
            return
        x, y = SCREEN_W - 470, SCREEN_H - 20 - len(msgs) * 22
        bg = pygame.Surface((460, len(msgs) * 22 + 10), pygame.SRCALPHA)
        bg.fill((10, 12, 16, 150))
        s.blit(bg, (x - 5, y - 5))
        for i, (d, text, col) in enumerate(msgs):
            line = f"{d.day:02d}.{d.month:02d}.{d.year}  {text}"
            if ui.font(13).size(line)[0] > 450:
                while ui.font(13).size(line + "…")[0] > 450:
                    line = line[:-1]
                line += "…"
            ui.draw_text(s, line, (x, y + i * 22), 13, col)

    def _menu(self, s):
        ov = pygame.Surface((SCREEN_W, SCREEN_H), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 150))
        s.blit(ov, (0, 0))
        rect = pygame.Rect(SCREEN_W // 2 - 180, SCREEN_H // 2 - 262, 360, 524)
        ui.panel(s, rect, alpha=250, title="Меню")
        items = [("Продолжить", lambda: setattr(self, "menu", False)), ("Сохранить (F5)", self._save),
                 (f"Музыка: {'ВЫКЛ' if audio.muted() else 'ВКЛ'} (M)", audio.toggle_mute),
                 ("Загрузить (F9)", self._load),
                 ("Настройки", lambda: (setattr(self, "menu", False), self.app.go(SettingsScreen(self.app, self)))),
                 ("Главное меню", lambda: self.app.go(MainMenu(self.app))),
                 ("Выйти из игры", self.app.quit)]
        for i, (t, cb) in enumerate(items):
            self.btn(s, (rect.x + 30, rect.y + 60 + i * 64, rect.w - 60, 50), t, cb, modal=True, size=18)

    def _news(self, s):
        g = self.game
        item = g.news[0]
        ov = pygame.Surface((SCREEN_W, SCREEN_H), pygame.SRCALPHA)
        ov.fill((0, 0, 0, 110))
        s.blit(ov, (0, 0))
        rect = pygame.Rect(0, 0, 760, 440)
        rect.center = (SCREEN_W // 2, SCREEN_H // 2)
        ui.panel(s, rect, alpha=252)
        pygame.draw.rect(s, C_GOLD, rect, 3, border_radius=12)
        head = pygame.Rect(rect.x + 16, rect.y + 14, rect.w - 32, 40)
        pygame.draw.rect(s, (226, 214, 184), head, border_radius=6)
        ui.draw_text(s, "ВЕСТИ МИРА", (head.x + 14, head.centery), 22, (40, 30, 20), bold=True, anchor="midleft")
        more = f" · ещё новостей: {len(g.news) - 1}" if len(g.news) > 1 else ""
        ui.draw_text(s, fmt_date(item["date"]) + more, (head.right - 14, head.centery), 15, (70, 60, 40),
                     anchor="midright")
        tag = item["tag"] if item["tag"] in g.countries else None
        tx = rect.x + 24
        if tag:
            c = g.countries[tag]
            ui.draw_leader(s, (rect.x + 24, rect.y + 72, 150, 200), tag)
            ui.flag(s, (rect.x + 24, rect.y + 282, 150, 96), c.color, tag)
            tx = rect.x + 196
        ui.draw_text(s, item["title"], (tx, rect.y + 72), 28, C_GOLD, bold=True, shadow=True)
        y = rect.y + 116
        for para in item["text"].split("\n"):
            for line in ui.wrap(para, 17, rect.right - tx - 24):
                ui.draw_text(s, line, (tx, y), 17)
                y += 24
        opts = item["options"] or [("Понятно" + (" (Enter)" if len(g.news) == 1 else " · дальше (Enter)"), None)]
        bw = (rect.right - tx - 24 - 12 * (len(opts) - 1)) // len(opts)
        for i, (label, action) in enumerate(opts):
            self.btn(s, (tx + i * (bw + 12), rect.bottom - 66, bw, 46), label,
                     lambda a=action: g.answer_news(a, item), modal=True, size=16, bold=True,
                     accent=C_GREEN if i == 0 else None)
        if len(g.news) > 2 and not item["options"]:
            self.btn(s, (rect.right - 190, rect.y + 70, 170, 28), "Закрыть все",
                     lambda: g.news.__setitem__(slice(None), [n for n in g.news if n["options"]]),
                     modal=True, size=13)

    def _switch(self, tag):
        g = self.game
        c = g.countries.get(tag)
        if not c or not c.alive:
            self._toast("Эта страна уже пала", C_BAD)
            return
        if tag != g.player and g.human(tag):
            self._toast("Этой страной играет другой игрок", C_BAD)
            return
        if self.guest:
            self.net.join(tag)
        g.player = tag
        g.over = None
        g.__dict__.pop("_friends_hour", None)
        g._vis_hour = -1
        self.app.renderer.fog, g.dirty_all = None, True
        self.spectate = self.choose = False
        self.sel_divs, self.sel_fleet, self.sel_prov = set(), None, None
        W = self.app.world
        self.app.renderer.center_on(float(W.cx[c.capital]), float(W.cy[c.capital]))
        self._toast(f"Теперь вы играете за: {c.name}", C_GOOD)

    def _watch(self):
        self.spectate, self.choose = True, False
        self.game.over = None
        self.app.renderer.fog, self.game.dirty_all = None, True

    def _spectate_bar(self, s):
        rect = pygame.Rect(SCREEN_W // 2 - 300, TOP_H + 8, 600, 46)
        ui.panel(s, rect, alpha=240)
        self._block.append(rect)
        text = "Кликните по стране на карте, за которую играть" if self.choose else "Режим наблюдателя"
        ui.draw_text(s, text, (rect.x + 16, rect.centery), 17, C_GOLD, bold=True, anchor="midleft")
        if not self.choose:
            self.btn(s, (rect.right - 210, rect.y + 6, 200, 34), "Играть за страну…",
                     lambda: setattr(self, "choose", True), size=14, accent=C_GREEN)

    def _game_over(self, s):
        ov = pygame.Surface((SCREEN_W, SCREEN_H), pygame.SRCALPHA)
        ov.fill((20, 0, 0, 170))
        s.blit(ov, (0, 0))
        ui.draw_text(s, "КАПИТУЛЯЦИЯ", (SCREEN_W // 2, SCREEN_H // 2 - 80), 64, C_BAD, bold=True, anchor="center",
                     shadow=True)
        ui.draw_text(s, f"{self.me.name} пала {fmt_date(self.game.date)}", (SCREEN_W // 2, SCREEN_H // 2), 22,
                     anchor="center")
        for i, (text, cb, col) in enumerate((("Наблюдать", self._watch, C_BLUE),
                                             ("Играть за другую страну", lambda: (self._watch(), setattr(self, "choose", True)), C_GREEN),
                                             ("Главное меню", lambda: self.app.go(MainMenu(self.app)), None))):
            self.btn(s, (SCREEN_W // 2 - 170, SCREEN_H // 2 + 50 + i * 60, 340, 50), text, cb, modal=True, size=18,
                     accent=col)

