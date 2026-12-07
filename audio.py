"""Музыка и звуки. Марши синтезируются numpy при первом запуске и сохраняются в assets/music/*.wav
(свои мелодии, без чужих записей). Если звуковой карты нет — всё тихо отключается."""
import os
import wave

import numpy as np
import pygame
from scipy.signal import lfilter

from settings import ASSETS, GFX

SR = 44100
MUSIC_DIR = os.path.join(ASSETS, "music")
VERSION = "v2"
_state = {"ok": None, "muted": False, "track": None, "click": None}

CHORDS = {
    "Am": (45, [57, 60, 64]), "F": (41, [57, 60, 65]), "C": (48, [55, 60, 64]), "G": (43, [55, 59, 62]),
    "E": (40, [56, 59, 64]), "Dm": (38, [57, 62, 65]), "Bb": (46, [58, 62, 65]), "Gm": (43, [55, 58, 62]),
    "A": (45, [57, 61, 64]),
}
R = None

MENU = dict(bpm=84, chords=["Am", "F", "C", "G", "Am", "F", "G", "E", "F", "G", "C", "Am", "Dm", "E", "Am", "Am"],
            melody=[(69, 2), (72, 1), (76, 1), (77, 3), (76, 1), (76, 2), (74, 1), (72, 1), (74, 4),
                    (69, 2), (72, 1), (76, 1), (81, 3), (79, 1), (76, 1), (74, 1), (72, 1), (71, 1), (71, 4),
                    (72, 2), (69, 2), (74, 2), (71, 2), (76, 2), (79, 2), (81, 4),
                    (77, 2), (74, 2), (76, 2), (68, 2), (69, 4), (R, 4)],
            snare=False)
WAR = dict(bpm=116, chords=["Dm", "Bb", "F", "C", "Dm", "Gm", "A", "A", "Dm", "Bb", "F", "C", "Gm", "A", "Dm", "Dm"],
           melody=[(74, 1.5), (74, .5), (77, 1), (81, 1), (82, 2), (81, 1), (77, 1), (81, 1.5), (79, .5), (77, 1),
                   (72, 1), (76, 3), (R, 1),
                   (74, 1.5), (74, .5), (77, 1), (81, 1), (79, 1.5), (82, .5), (86, 2), (85, 1.5), (81, .5),
                   (76, 1), (73, 1), (81, 3), (R, 1),
                   (74, 1.5), (74, .5), (77, 1), (81, 1), (82, 2), (81, 1), (77, 1), (81, 1.5), (79, .5), (77, 1),
                   (72, 1), (72, 1), (76, 1), (79, 2),
                   (82, 1.5), (81, .5), (79, 1), (74, 1), (81, 1.5), (79, .5), (76, 1), (73, 1), (74, 4),
                   (R, 2), (69, .5), (69, .5), (74, 1)],
           snare=True)


def _hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def _env(n, a=0.02, r=0.12):
    e = np.ones(n)
    na, nr = min(n, int(a * SR)), min(n, int(r * SR))
    e[:na] = np.linspace(0, 1, na)
    if nr:
        e[-nr:] *= np.linspace(1, 0, nr)
    return e


def _brass(m, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = _hz(m) * (1 + 0.004 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t * 3, 0, 1))
    ph = 2 * np.pi * np.cumsum(f) / SR
    w = sum(np.sin(k * ph) / k ** 1.8 for k in range(1, 6))
    w = lfilter([0.4], [1, -0.6], w)
    return w * _env(n, 0.07, 0.18) * 0.22


def _strings(m, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    w = np.zeros(n)
    for det in (-0.08, 0.0, 0.08):
        w += 2 * ((_hz(m + det) * t * (1 + 0.003 * np.sin(2 * np.pi * 5 * t))) % 1.0) - 1
    w = lfilter([0.05], [1, -0.95], w)
    return w * _env(n, 0.15, 0.25) * 0.5


def _reverb(x):
    """Простой «зал»: несколько гребенчатых фильтров с обратной связью."""
    out = np.zeros_like(x)
    for d, g in ((1557, 0.8), (1617, 0.78), (1491, 0.79), (1422, 0.77), (2003, 0.7)):
        y = x.copy()
        for i in range(d, len(y), d):
            y[i:i + d] += g * y[i - d:i - d + len(y[i:i + d])]
        out += y
    return x * 0.75 + out * 0.05


def _pad(notes, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    w = np.zeros(n)
    for m in notes:
        for det in (-0.12, 0.12):
            ph = (_hz(m + det) * t) % 1.0
            w += 2 * ph - 1
    w = lfilter([0.06], [1, -0.94], w)
    return w * _env(n, 0.25, 0.3) * 0.18


def _bass(m, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    w = np.sin(2 * np.pi * _hz(m) * t) + 0.3 * np.sin(4 * np.pi * _hz(m) * t)
    return w * np.exp(-t * 3) * _env(n, 0.005, 0.05) * 0.35


def _timpani(dur=0.9):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = 70 * (1 + 0.3 * np.exp(-t * 20))
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 5) * 0.5


def _snare(dur=0.18, amp=0.25):
    n = int(dur * SR)
    t = np.arange(n) / SR
    rng = np.random.default_rng(int(amp * 1000))
    w = lfilter([1, -1], [1, -0.6], rng.normal(0, 1, n)) * 0.5 + np.sin(2 * np.pi * 190 * t)
    return w * np.exp(-t * 28) * amp


def _add(buf, x, i):
    j = min(len(buf), i + len(x))
    if i < j:
        buf[i:j] += x[: j - i]


def compose(song):
    beat = 60.0 / song["bpm"]
    bars = len(song["chords"])
    total = int(bars * 4 * beat * SR)
    buf = np.zeros(total + SR)
    for b, ch in enumerate(song["chords"]):
        bass, notes = CHORDS[ch]
        i0 = int(b * 4 * beat * SR)
        _add(buf, _pad(notes, 4 * beat), i0)
        for k in range(4):
            _add(buf, _bass(bass if k % 2 == 0 else bass + 7, beat * 0.9), i0 + int(k * beat * SR))
        if song["snare"]:
            for k in range(8):
                _add(buf, _snare(amp=0.14 if k % 2 == 0 else 0.06), i0 + int(k * beat / 2 * SR))
            _add(buf, _timpani(0.5), i0)
        else:
            _add(buf, _timpani(), i0)
            _add(buf, _timpani() * 0.6, i0 + int(2 * beat * SR))
    pos = 0.0
    for m, d in song["melody"]:
        if m is not None:
            _add(buf, _brass(m, d * beat * 0.95), int(pos * beat * SR))
            _add(buf, _strings(m - 12, d * beat * 0.98) * 0.5, int(pos * beat * SR))
        pos += d
    buf = _reverb(buf)[:total]
    tail = int(0.05 * SR)
    buf[:tail] *= np.linspace(0, 1, tail)
    buf[-tail:] *= np.linspace(1, 0, tail)
    buf /= max(1e-6, np.abs(buf).max()) / 0.85
    return (buf * 32767).astype(np.int16)


def _write(path, pcm):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def _ready():
    if _state["ok"] is None:
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(SR, -16, 1, 1024)
            _state["ok"] = True
        except pygame.error:
            _state["ok"] = False
    return _state["ok"]


def track_path(name):
    path = os.path.join(MUSIC_DIR, f"{name}_{VERSION}.wav")
    if not os.path.exists(path):
        _write(path + ".tmp", compose(MENU if name == "menu" else WAR))
        os.replace(path + ".tmp", path)
    return path


CUSTOM_DIR = os.path.join(MUSIC_DIR, "custom")
EXTS = (".ogg", ".mp3", ".wav", ".flac")


def custom_tracks():
    """Свои треки игрока из assets/music/custom (ogg/mp3/wav/flac)."""
    try:
        return sorted(os.path.join(CUSTOM_DIR, f) for f in os.listdir(CUSTOM_DIR) if f.lower().endswith(EXTS))
    except OSError:
        return []


def _play_file(path, loops):
    pygame.mixer.music.load(path)
    pygame.mixer.music.set_volume(_vol())
    pygame.mixer.music.play(loops, fade_ms=1500)


def play_music(name):
    """Меню: трек с 'menu' в имени (или первый). Игра: случайные треки по очереди.
    Без своих файлов музыка не играет (синтезатор звучал плохо)."""
    if not _ready() or _state["track"] == name:
        return
    tracks = custom_tracks()
    if not tracks:
        return
    _state["track"] = name
    try:
        if name == "menu":
            menu = [t for t in tracks if "menu" in os.path.basename(t).lower()] or tracks[:1]
            _play_file(menu[0], -1)
        else:
            _next_war()
    except (pygame.error, OSError):
        pass


def _next_war():
    import random
    tracks = [t for t in custom_tracks() if "menu" not in os.path.basename(t).lower()] or custom_tracks()
    if tracks:
        _play_file(random.choice(tracks), 0)


def update():
    """Каждый кадр: в игре по окончании трека включаем следующий."""
    if _state["ok"] and _state["track"] == "war" and not pygame.mixer.music.get_busy():
        try:
            _next_war()
        except (pygame.error, OSError):
            _state["track"] = None


def _vol():
    return 0 if _state["muted"] else GFX["music"] / 100


def set_volume():
    if _state["ok"]:
        pygame.mixer.music.set_volume(_vol())


def toggle_mute():
    _state["muted"] = not _state["muted"]
    if _ready():
        pygame.mixer.music.set_volume(_vol())
    return _state["muted"]


def muted():
    return _state["muted"]


def click():
    if not _ready() or _state["muted"] or not GFX["sound"]:
        return
    if _state["click"] is None:
        n = int(0.05 * SR)
        t = np.arange(n) / SR
        w = np.sin(2 * np.pi * (900 - 4000 * t) * t) * np.exp(-t * 70) * 0.35
        try:
            ch = pygame.mixer.get_init()[2]
            pcm = np.repeat((w * 32767).astype(np.int16)[:, None], ch, axis=1)
            _state["click"] = pygame.mixer.Sound(buffer=pcm.tobytes())
        except pygame.error:
            _state["click"] = False
    if _state["click"]:
        _state["click"].play()
