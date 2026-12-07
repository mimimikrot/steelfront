"""Элементы интерфейса: шрифты, текст, яркие «игровые» кнопки и панели, настоящие флаги, картинки."""
import os
import zlib

import pygame

import audio
from settings import ASSETS, C_BLUE, C_BORDER, C_DIM, C_GOLD, C_GREEN, C_PANEL, C_PANEL2, C_TEXT

_fonts = {}
_texts = {}
_images = {}
FLAG_MODE = None


def font(size, bold=False):
    key = (size, bold)
    f = _fonts.get(key)
    if f is None:
        f = _fonts[key] = pygame.font.SysFont("segoeui,arial,dejavusans", size, bold=bold)
    return f


def text_surf(text, size, color=C_TEXT, bold=False):
    key = (text, size, color, bold)
    s = _texts.get(key)
    if s is None:
        if len(_texts) > 6000:
            _texts.clear()
        s = _texts[key] = font(size, bold).render(text, True, color)
    return s


def draw_text(surf, text, pos, size=16, color=C_TEXT, bold=False, anchor="topleft", shadow=False):
    s = text_surf(text, size, color, bold)
    r = s.get_rect(**{anchor: pos})
    if shadow:
        sh = text_surf(text, size, (0, 0, 0), bold)
        surf.blit(sh, r.move(2, 2))
    surf.blit(s, r)
    return r


def wrap(text, size, width, bold=False):
    words, lines, cur = text.split(), [], ""
    f = font(size, bold)
    for w in words:
        t = (cur + " " + w).strip()
        if f.size(t)[0] <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def image(rel, size=None, alpha=False):
    """Картинка из assets/ (кэшируется). None, если файла нет."""
    key = (rel, size, alpha)
    if key in _images:
        return _images[key]
    path = os.path.join(ASSETS, rel)
    img = None
    if os.path.exists(path):
        try:
            img = pygame.image.load(path)
            img = img.convert_alpha() if alpha else img.convert()
            if size:
                img = pygame.transform.smoothscale(img, size)
        except pygame.error:
            img = None
    _images[key] = img
    return img


def _shade(c, k):
    return tuple(max(0, min(255, int(v * k))) for v in c)


def _lighten(c, a):
    return tuple(min(255, int(v + (255 - v) * a)) for v in c)


def panel(surf, rect, alpha=235, title=None):
    rect = pygame.Rect(rect)
    s = pygame.Surface(rect.size, pygame.SRCALPHA)
    pygame.draw.rect(s, (*C_PANEL, alpha), s.get_rect(), border_radius=12)
    if title:
        pygame.draw.rect(s, (*C_PANEL2, alpha), (0, 0, rect.w, min(42, rect.h)), border_top_left_radius=12,
                         border_top_right_radius=12)
    surf.blit(s, rect.topleft)
    pygame.draw.rect(surf, C_BORDER, rect, 2, border_radius=12)
    if title:
        draw_text(surf, title.upper(), (rect.x + 16, rect.y + 9), 19, C_GOLD, bold=True, shadow=True)
    return rect


def bar(surf, rect, frac, color, bg=(30, 36, 54)):
    rect = pygame.Rect(rect)
    r = min(4, rect.h // 2)
    pygame.draw.rect(surf, bg, rect, border_radius=r)
    w = int(rect.w * max(0.0, min(1.0, frac)))
    if w > 0:
        pygame.draw.rect(surf, color, (rect.x, rect.y, w, rect.h), border_radius=r)


def _flag_surface(tag, w, h):
    key = ("flag", tag, FLAG_MODE, w, h)
    if key in _images:
        return _images[key]
    img = None
    for rel in ([f"flags/{FLAG_MODE}_{tag}.png"] if FLAG_MODE else []) + [f"flags/{tag}.png"]:
        img = image(rel, alpha=True)
        if img is not None:
            img = pygame.transform.smoothscale(img, (w, h))
            break
    _images[key] = img
    return img


def flag(surf, rect, color, tag):
    """Настоящий флаг страны (assets/flags), иначе — условный узор в её цвете."""
    rect = pygame.Rect(rect)
    img = _flag_surface(tag, rect.w, rect.h)
    if img is not None:
        surf.blit(img, rect)
        pygame.draw.rect(surf, (10, 10, 10), rect, 1)
        return
    h = zlib.crc32(tag.encode())
    light = _lighten(color, 0.55)
    dark = _shade(color, 0.55)
    style = h % 4
    pygame.draw.rect(surf, color, rect)
    if style == 0:
        w = rect.w // 3
        pygame.draw.rect(surf, light, (rect.x + w, rect.y, w, rect.h))
        pygame.draw.rect(surf, dark, (rect.x + 2 * w, rect.y, rect.w - 2 * w, rect.h))
    elif style == 1:
        hh = rect.h // 3
        pygame.draw.rect(surf, light, (rect.x, rect.y + hh, rect.w, hh))
        pygame.draw.rect(surf, dark, (rect.x, rect.y + 2 * hh, rect.w, rect.h - 2 * hh))
    elif style == 2:
        pygame.draw.rect(surf, light, (rect.x, rect.y + rect.h * 2 // 5, rect.w, rect.h // 5))
        pygame.draw.rect(surf, light, (rect.x + rect.w // 3, rect.y, rect.w // 6, rect.h))
    else:
        pygame.draw.rect(surf, dark, (rect.x, rect.y, rect.w // 2, rect.h // 2))
        pygame.draw.circle(surf, light, (rect.x + rect.w // 4, rect.y + rect.h // 4), max(2, rect.h // 7))
    pygame.draw.rect(surf, (10, 10, 10), rect, 1)


def chunky(surf, rect, color, radius=10, depth=4, outline=(12, 16, 28)):
    """Объёмная «игровая» плашка: светлый верх, тёмный низ-подложка, обводка."""
    rect = pygame.Rect(rect)
    pygame.draw.rect(surf, _shade(color, 0.55), rect.move(0, depth), border_radius=radius)
    pygame.draw.rect(surf, color, rect, border_radius=radius)
    hi = pygame.Rect(rect.x + 3, rect.y + 3, rect.w - 6, max(2, rect.h // 2 - 3))
    pygame.draw.rect(surf, _lighten(color, 0.22), hi, border_radius=max(2, radius - 3))
    pygame.draw.rect(surf, outline, rect.inflate(2, 2).move(0, 0), 2, border_radius=radius + 1)


class Button:
    def __init__(self, rect, text, cb=None, size=16, enabled=True, tooltip=None, bold=False, accent=None):
        self.rect = pygame.Rect(rect)
        self.text = text
        self.cb = cb
        self.size = size
        self.enabled = enabled
        self.tooltip = tooltip
        self.bold = bold
        self.accent = accent
        self.active = False

    def draw(self, surf, mouse):
        hover = self.enabled and self.rect.collidepoint(mouse)
        pressed = hover and pygame.mouse.get_pressed()[0]
        if not self.enabled:
            base = (78, 84, 100)
        elif self.active:
            base = C_GREEN
        else:
            base = self.accent or C_BLUE
        if hover:
            base = _lighten(base, 0.15)
        r = self.rect.move(0, 2) if pressed else self.rect
        depth = 1 if pressed else (3 if self.rect.h < 30 else 4)
        chunky(surf, r, base, radius=min(10, self.rect.h // 3), depth=depth)
        col = C_TEXT if self.enabled else C_DIM
        draw_text(surf, self.text, r.center, self.size, col, True, anchor="center", shadow=self.enabled)

    def handle(self, e):
        if e.type == pygame.MOUSEBUTTONDOWN and e.button == 1 and self.enabled and self.rect.collidepoint(e.pos):
            audio.click()
            if self.cb:
                self.cb()
            return True
        return False


def tooltip(surf, text, pos):
    lines = text.split("\n")
    w = max(font(14).size(l)[0] for l in lines) + 20
    h = len(lines) * 19 + 14
    x = min(pos[0] + 16, surf.get_width() - w - 4)
    y = min(pos[1] + 16, surf.get_height() - h - 4)
    panel(surf, (x, y, w, h), alpha=245)
    for i, l in enumerate(lines):
        draw_text(surf, l, (x + 10, y + 7 + i * 19), 14)


_rounded = {}


def cover(img, size):
    """Масштаб с сохранением пропорций и обрезкой по центру — без растягивания."""
    w, h = size
    k = max(w / img.get_width(), h / img.get_height())
    sw, sh = max(w, round(img.get_width() * k)), max(h, round(img.get_height() * k))
    big = pygame.transform.smoothscale(img, (sw, sh))
    return big.subsurface(pygame.Rect((sw - w) // 2, (sh - h) // 2, w, h)).copy()


def rounded_picture(rel, size):
    key = (rel, size)
    if key not in _rounded:
        img = image(rel)
        if img is not None:
            img = cover(img, size)
            mask = pygame.Surface(size, pygame.SRCALPHA)
            pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=8)
            img = img.convert_alpha()
            img.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        _rounded[key] = img
    return _rounded[key]


_leader_names = None


def leader(tag):
    """(картинка 'leaders/<режим>_<тег>.jpg' или None, имя или '')."""
    global _leader_names
    if _leader_names is None:
        try:
            import json
            with open(os.path.join(ASSETS, "leaders", "names.json"), encoding="utf-8") as f:
                _leader_names = json.load(f)
        except (OSError, ValueError):
            _leader_names = {}
    key = f"{FLAG_MODE}_{tag}"
    if os.path.exists(os.path.join(ASSETS, "custom", "leaders", key + ".jpg")):
        return f"custom/leaders/{key}.jpg", ""
    return f"leaders/{key}.jpg", _leader_names.get(key, "")


def draw_leader(surf, rect, tag):
    """Портрет лидера с подписью; False, если портрета нет."""
    rect = pygame.Rect(rect)
    rel, name = leader(tag)
    if rounded_picture(rel, rect.size) is None:
        return False
    pygame.draw.rect(surf, (10, 12, 18), rect.inflate(4, 4), border_radius=10)
    card_picture(surf, rect, rel)
    pygame.draw.rect(surf, C_GOLD, rect.inflate(4, 4), 2, border_radius=10)
    if name:
        for i, line in enumerate(wrap(name, 12, rect.w + 30, bold=True)[:2]):
            draw_text(surf, line, (rect.centerx, rect.bottom + 6 + i * 15), 12, C_TEXT, bold=True, anchor="midtop",
                      shadow=True)
    return True


def card_picture(surf, rect, rel):
    """Фото со скруглёнными углами; если фото нет — тёмная плашка."""
    rect = pygame.Rect(rect)
    pic = rounded_picture(rel, rect.size)
    if pic is None:
        pygame.draw.rect(surf, (30, 38, 60), rect, border_radius=8)
        return False
    surf.blit(pic, rect)
    return True
