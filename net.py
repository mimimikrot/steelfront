import io
import json
import pickle
import queue
import socket
import struct
import threading
import time
import zlib

import numpy as np

import generals
from country import Country
from game import Game

DISCOVERY_PORT = 50777
GAME_PORT = 50778
SNAPSHOT_EVERY = 0.2

GAME_ACTIONS = {"order_move", "order_fleet", "queue_build", "order", "cancel", "strike", "declare_war",
                "call_allies", "offer_peace", "join_faction", "leave_faction", "propose_alliance",
                "break_alliance", "gift_manpower", "request", "sell_arms", "stop_units", "gift", "answer_offer",
                "plan_toggle", "plan_add", "plan_zone", "plan_set_divs", "plan_control", "set_auto_front",
                "order_front"}
ASK_HOST = {"request", "propose_alliance", "offer_peace", "sell_arms", "call_allies", "strike", "declare_war"}
COUNTRY_ACTIONS = {"start_research", "stop_research"}
GENERAL_ACTIONS = {"hire", "assign", "release", "auto_assign"}
LISTS = ("production", "shipyard", "construction")


class SafeUnpickler(pickle.Unpickler):
    ALLOWED = {("game", "Game"), ("units", "Division"), ("units", "Fleet"), ("units", "Ship"),
               ("country", "Country"), ("random", "Random"), ("datetime", "datetime"), ("datetime", "date"),
               ("datetime", "timedelta"), ("collections", "defaultdict"), ("collections", "deque"),
               ("builtins", "list"), ("builtins", "set"), ("builtins", "frozenset"), ("builtins", "dict"),
               ("builtins", "tuple"), ("builtins", "int"), ("builtins", "float"), ("builtins", "str")}
    NUMPY = {"_frombuffer", "dtype", "scalar", "ndarray", "_reconstruct"}

    def find_class(self, module, name):
        if (module, name) in self.ALLOWED or (module.split(".")[0] == "numpy" and name in self.NUMPY):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"запрещено: {module}.{name}")


def load_snapshot(blob):
    return SafeUnpickler(io.BytesIO(zlib.decompress(blob))).load()


def _send(sock, data):
    sock.sendall(struct.pack("!I", len(data)) + data)


def _recv(sock):
    head = _recv_n(sock, 4)
    return _recv_n(sock, struct.unpack("!I", head)[0])


def _recv_n(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("соединение закрыто")
        buf += chunk
    return bytes(buf)



def _enc(v, game):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, Country):
        return {"$c": v.tag}
    if isinstance(v, (set, frozenset, tuple)):
        v = list(v)
    if isinstance(v, list):
        for c in game.countries.values():
            for attr in LISTS:
                if getattr(c, attr) is v:
                    return {"$l": [c.tag, attr]}
        return [_enc(x, game) for x in v]
    if isinstance(v, dict):
        return {k: _enc(x, game) for k, x in v.items()}
    return v


def _dec(v, game):
    if isinstance(v, dict):
        if "$c" in v:
            return game.countries[v["$c"]]
        if "$l" in v:
            tag, attr = v["$l"]
            assert attr in LISTS
            return getattr(game.countries[tag], attr)
        return {k: _dec(x, game) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x, game) for x in v]
    return v


def encode_call(fn, args, kw, game):
    owner = getattr(fn, "__self__", None)
    name = fn.__name__
    if owner is game or getattr(Game, name, None) is fn:
        target = ["g"]
    elif isinstance(owner, Country):
        target = ["c", owner.tag]
    elif fn is getattr(generals, name, None):
        target, args = ["gen"], args[1:]
    else:
        raise ValueError(f"нельзя отправить по сети: {name}")
    return json.dumps({"t": target, "f": name, "a": _enc(list(args), game), "k": _enc(kw, game)}).encode()


def apply_call(game, data, tag=None):
    m = json.loads(data)
    t, name = m["t"], m["f"]
    if t[0] == "g" and name in GAME_ACTIONS:
        fn = getattr(game, name)
    elif t[0] == "c" and name in COUNTRY_ACTIONS:
        fn = getattr(game.countries[t[1]], name)
    elif t[0] == "gen" and name in GENERAL_ACTIONS:
        fn = getattr(generals, name)
    else:
        return
    args = ([game] if t[0] == "gen" else []) + _dec(m["a"], game)
    kw = _dec(m["k"], game)
    if name == "cancel":
        c, lst, item = args
        item = next((x for x in lst if {k: v for k, v in x.items() if k != "progress"}
                     == {k: v for k, v in item.items() if k != "progress"}), None)
        args = [c, lst, item]
    res = fn(*args, **kw)
    if tag and name in ASK_HOST and isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], str):
        game.notify(tag, res[1], (150, 220, 150) if res[0] else (230, 130, 110))



class Server:
    is_client = False

    def __init__(self, name):
        self.name = name
        self.mode = ""
        self.cmds = queue.Queue()
        self.peers = {}
        self.blob = None
        self.blob_ev = threading.Condition()
        self.alive = True
        self._last = 0.0
        self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp.bind(("", GAME_PORT))
        self.tcp.listen()
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._announce, daemon=True).start()

    def _announce(self):
        while self.alive:
            msg = json.dumps({"steelfront": 1, "name": self.name, "mode": self.mode, "port": GAME_PORT,
                              "players": 1 + len(self.peers)}).encode()
            try:
                ips = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
            except OSError:
                ips = set()
            for ip in ips | {""}:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                        u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                        u.bind((ip, 0))
                        u.sendto(msg, ("255.255.255.255", DISCOVERY_PORT))
                except OSError:
                    pass
            time.sleep(1.0)

    def _accept(self):
        n = 0
        while self.alive:
            try:
                sock, _ = self.tcp.accept()
            except OSError:
                return
            n += 1
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.peers[n] = [sock, None]
            threading.Thread(target=self._reader, args=(n, sock), daemon=True).start()
            threading.Thread(target=self._writer, args=(n, sock), daemon=True).start()

    def _reader(self, n, sock):
        try:
            while self.alive:
                data = _recv(sock)
                kind, body = data[:1], data[1:]
                self.cmds.put((n, kind, body))
        except (OSError, ConnectionError):
            pass
        self.cmds.put((n, b"q", b""))

    def _writer(self, n, sock):
        sent = None
        try:
            while self.alive and n in self.peers:
                with self.blob_ev:
                    self.blob_ev.wait_for(lambda: self.blob is not sent or not self.alive, timeout=1.0)
                    blob = self.blob
                if blob is not None and blob is not sent:
                    _send(sock, blob)
                    sent = blob
        except OSError:
            pass

    def tick(self, game, paused, speed):
        self.mode = game.mode
        while not self.cmds.empty():
            n, kind, body = self.cmds.get()
            peer = self.peers.get(n)
            if kind == b"j" and peer:
                tag = body.decode()
                if tag in game.countries and tag != game.player and tag not in game.humans:
                    peer[1] = tag
                    game.humans = frozenset(game.humans | {tag})
                    game.notify(game.player, f"К игре подключился игрок: {game.countries[tag].name}", (120, 220, 255))
            elif kind == b"c" and peer and peer[1]:
                try:
                    apply_call(game, body, peer[1])
                except Exception as ex:
                    print("net: действие отклонено:", ex)
            elif kind == b"q" and peer:
                self.peers.pop(n, None)
                if peer[1]:
                    game.notify(game.player, f"Игрок отключился: {game.countries[peer[1]].name}", (255, 160, 120))
        game.humans = frozenset(p[1] for p in self.peers.values() if p[1])
        if "offers" in game.__dict__:
            game.offers[:] = [o for o in game.offers if game.human(o["to"])]
        now = time.monotonic()
        if self.peers and now - self._last >= SNAPSHOT_EVERY:
            self._last = now
            game.net_state = (paused, speed)
            blob = zlib.compress(pickle.dumps(game, protocol=pickle.HIGHEST_PROTOCOL), 1)
            with self.blob_ev:
                self.blob = blob
                self.blob_ev.notify_all()

    def close(self):
        self.alive = False
        with self.blob_ev:
            self.blob_ev.notify_all()
        for s in [self.tcp] + [p[0] for p in list(self.peers.values())]:
            try:
                s.close()
            except OSError:
                pass



class Client:
    is_client = True

    def __init__(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.first = _recv(self.sock)
        self.sock.settimeout(None)
        self.latest = None
        self.alive = True
        self.lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while self.alive:
                blob = _recv(self.sock)
                with self.lock:
                    self.latest = blob
        except (OSError, ConnectionError):
            self.alive = False

    def take(self):
        with self.lock:
            blob, self.latest = self.latest, None
        return blob

    def join(self, tag):
        _send(self.sock, b"j" + tag.encode())

    def call(self, fn, args, kw, game):
        try:
            _send(self.sock, b"c" + encode_call(fn, args, kw, game))
        except OSError:
            self.alive = False

    def close(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:

    def __init__(self):
        self.servers = {}
        self.alive = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind(("", DISCOVERY_PORT))
        except OSError:
            self.alive = False
            return
        self.sock.settimeout(0.5)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        while self.alive:
            try:
                data, (ip, _) = self.sock.recvfrom(2048)
                info = json.loads(data)
                if info.get("steelfront") == 1:
                    self.servers[(ip, int(info["port"]))] = (info, time.monotonic())
            except socket.timeout:
                continue
            except (OSError, ValueError, KeyError):
                if not self.alive:
                    return

    def list(self):
        now = time.monotonic()
        return [(addr, info) for addr, (info, t) in sorted(self.servers.items()) if now - t < 3.5]

    def close(self):
        self.alive = False
        self.sock.close()
