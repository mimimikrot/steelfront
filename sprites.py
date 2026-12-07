"""Значки войск на карте: танк, солдат, пушка, грузовик, БТР, корабль.
Рисуются один раз в высоком разрешении белым силуэтом с чёрной обводкой и кэшируются по цвету и размеру."""
import pygame

S = 4
BW, BH = 50, 36
_sil = {}
_cache = {}


def _p(pts):
    return [(x * S, y * S) for x, y in pts]


def _r(x, y, w, h):
    return pygame.Rect(x * S, y * S, w * S, h * S)


def _draw_shape(s, utype, c):
    """Силуэт одного типа войск цветом c на поверхности BW*S x BH*S."""
    if utype == "tank":
        pygame.draw.rect(s, c, _r(6, 22, 38, 9), border_radius=4 * S)
        pygame.draw.polygon(s, c, _p([(9, 22), (12, 15), (40, 15), (43, 22)]))
        pygame.draw.rect(s, c, _r(17, 8, 15, 8), border_radius=3 * S)
        pygame.draw.rect(s, c, _r(31, 10, 15, 3))
    elif utype == "infantry":
        pygame.draw.circle(s, c, (25 * S, 9 * S), 4 * S)
        pygame.draw.ellipse(s, c, _r(19, 4, 12, 5))
        pygame.draw.rect(s, c, _r(21, 13, 8, 11), border_radius=2 * S)
        pygame.draw.polygon(s, c, _p([(21, 23), (25, 23), (22, 33), (18, 33)]))
        pygame.draw.polygon(s, c, _p([(25, 23), (29, 23), (32, 33), (28, 33)]))
        pygame.draw.line(s, c, (14 * S, 30 * S), (36 * S, 8 * S), 2 * S)
    elif utype == "artillery":
        pygame.draw.line(s, c, (16 * S, 22 * S), (44 * S, 8 * S), 4 * S)
        pygame.draw.polygon(s, c, _p([(8, 30), (20, 20), (24, 24), (12, 32)]))
        pygame.draw.circle(s, c, (20 * S, 26 * S), 7 * S)
    elif utype == "anti_tank":
        pygame.draw.polygon(s, c, _p([(14, 12), (26, 10), (26, 26), (14, 26)]))
        pygame.draw.line(s, c, (20 * S, 17 * S), (46 * S, 15 * S), 3 * S)
        pygame.draw.circle(s, c, (20 * S, 28 * S), 5 * S)
        pygame.draw.line(s, c, (16 * S, 27 * S), (5 * S, 33 * S), 2 * S)
    elif utype == "motorized":
        pygame.draw.rect(s, c, _r(6, 10, 24, 15), border_radius=2 * S)
        pygame.draw.polygon(s, c, _p([(30, 14), (39, 14), (44, 20), (44, 25), (30, 25)]))
        pygame.draw.circle(s, c, (13 * S, 27 * S), 5 * S)
        pygame.draw.circle(s, c, (37 * S, 27 * S), 5 * S)
    elif utype == "mechanized":
        pygame.draw.polygon(s, c, _p([(5, 26), (8, 14), (36, 12), (45, 20), (45, 26)]))
        pygame.draw.rect(s, c, _r(20, 7, 9, 6), border_radius=2 * S)
        pygame.draw.line(s, c, (27 * S, 9 * S), (40 * S, 8 * S), 2 * S)
        for x in (11, 22, 33, 41):
            pygame.draw.circle(s, c, (x * S, 28 * S), 4 * S)
    else:
        pygame.draw.polygon(s, c, _p([(3, 22), (47, 22), (41, 31), (8, 31)]))
        pygame.draw.rect(s, c, _r(15, 14, 18, 8), border_radius=S)
        pygame.draw.rect(s, c, _r(22, 6, 4, 9))
        pygame.draw.line(s, c, (32 * S, 17 * S), (44 * S, 15 * S), 2 * S)


def _silhouette(utype):
    if utype not in _sil:
        w, h = BW * S, BH * S
        white = pygame.Surface((w, h), pygame.SRCALPHA)
        _draw_shape(white, utype, (255, 255, 255, 255))
        black = pygame.Surface((w, h), pygame.SRCALPHA)
        _draw_shape(black, utype, (12, 14, 20, 255))
        out = pygame.Surface((w, h), pygame.SRCALPHA)
        k = int(S * 1.6)
        for dx, dy in ((-k, 0), (k, 0), (0, -k), (0, k), (-k, -k), (k, k), (-k, k), (k, -k)):
            out.blit(black, (dx, dy))
        out.blit(white, (0, 0))
        _sil[utype] = out
    return _sil[utype]


def marker(utype, color, w, h):
    """Готовый значок: плашка цвета страны, сверху силуэт войска."""
    key = (utype, color, w, h)
    s = _cache.get(key)
    if s is None:
        if len(_cache) > 3000:
            _cache.clear()
        big = pygame.Surface((BW * S, BH * S), pygame.SRCALPHA)
        rad = 9 * S
        dark = tuple(int(v * 0.6) for v in color)
        pygame.draw.rect(big, (*dark, 255), big.get_rect().move(0, 2 * S), border_radius=rad)
        pygame.draw.rect(big, (*color, 255), big.get_rect().inflate(0, -2 * S).move(0, -S), border_radius=rad)
        light = tuple(min(255, int(v + (255 - v) * 0.25)) for v in color)
        pygame.draw.rect(big, (*light, 255), pygame.Rect(3 * S, 2 * S, (BW - 6) * S, 12 * S), border_radius=rad - S)
        pygame.draw.rect(big, (10, 12, 18, 255), big.get_rect(), 2 * S, border_radius=rad)
        sil = pygame.transform.smoothscale(_silhouette(utype), (int(BW * S * 0.86), int(BH * S * 0.86)))
        big.blit(sil, sil.get_rect(center=(BW * S // 2, BH * S // 2)))
        s = _cache[key] = pygame.transform.smoothscale(big, (w, h))
    return s
