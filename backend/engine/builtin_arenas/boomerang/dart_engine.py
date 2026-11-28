"""Exact pure-Python port of chen-006/meow-ai-arena Episode 11 Boomerang Brawl (dartfu-v3).

Preserves 64-bit integer physics, rdiv/fdiv/isqrt, SplitMix64 spawn jitter, 4-tick
observation delay, grass stealth, throw/hang/return curve, slash + narrow-cone block,
kick + 12-tick stun slide + end-of-stun pit check, 3-phase dash + dash-slash,
wall-piercing recall, dart-vs-dart clash, progressive map collapse, and exact FFA scoring.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

ENGINE_VERSION = "dartfu-v3"
MAX_DELAY = 20
MAXP = 8
TICKS = 20
FULL = 36000
CELL = 500
UNIT = 1000

M_DUEL, M_FFA, M_TEAM = 0, 1, 2
MODE_PLAYERS = (2, 4, 8)

C_FLOOR, C_WALL, C_PIT, C_GRASS = 0, 1, 2, 3
CELL_CHAR = (".", "#", "~", '"')

S_FREE, S_THROW, S_THROWN, S_SLASH, S_SLASHED = 0, 1, 2, 3, 4
S_KICK, S_KICKED, S_DASH, S_STUN, S_RECALL, S_DEAD = 5, 6, 7, 8, 9, 10
PSTATE_NAME = ("free", "throw", "thrown", "slash", "slashed", "kick", "kicked", "dash", "stun", "recall", "dead")

D_HAND, D_OUT, D_BACK, D_GROUND, D_RISE, D_GONE, D_CALL = 0, 1, 2, 3, 4, 5, 6
A_NONE, A_THROW, A_MELEE, A_DASH, A_RECALL = 0, 1, 2, 3, 4
K_NONE, K_DART, K_SLASH, K_FALL = 0, 1, 2, 3
CAUSE_NAME = ("none", "dart", "slash", "fall")


def dart_flying(st: int) -> bool:
    return st in (D_OUT, D_BACK, D_CALL)


# ------------------------------------------------------------------ Integer math

def iclamp(v: int, lo: int, hi: int) -> int:
    return lo if v < lo else (hi if v > hi else v)


def rdiv(a: int, b: int) -> int:
    """Round half away from zero (matches dart.hpp rdiv)."""
    return (a + b // 2) // b if a >= 0 else -((-a + b // 2) // b)


def fdiv(a: int, b: int) -> int:
    """Floor division (Python // is exact floor division for b > 0)."""
    return a // b


def isqrt(n: int) -> int:
    if n <= 0:
        return 0
    import math
    return math.isqrt(n)


def ilen(x: int, y: int) -> int:
    return isqrt(x * x + y * y)


def scale_to(x: int, y: int, length: int) -> Tuple[bool, int, int]:
    if abs(x) < 100000 and abs(y) < 100000:
        x *= 1000
        y *= 1000
    L = ilen(x, y)
    if L == 0:
        return False, 0, 0
    return True, rdiv(x * length, L), rdiv(y * length, L)


def cap_len(x: int, y: int, cap: int) -> Tuple[int, int]:
    L = ilen(x, y)
    if L > cap:
        return rdiv(x * cap, L), rdiv(y * cap, L)
    return x, y


def _build_trig_table() -> List[int]:
    S = 1000000000
    table = [0] * 9001
    for k in range(9001):
        x = rdiv(k * 3141592654, 18000)
        x2 = rdiv(x * x, S)
        term = x
        total = x
        for m in range(1, 13):
            term = rdiv(term * x2, S)
            term = rdiv(term, (2 * m) * (2 * m + 1))
            total += -term if (m & 1) else term
        table[k] = rdiv(total, 1000)
    table[0] = 0
    table[9000] = 1000000
    return table


_TRIG = _build_trig_table()


def norm_angle(a: int) -> int:
    return a % FULL


def iatan2(y: int, x: int) -> int:
    if x == 0 and y == 0:
        return 0
    ax, ay = abs(x), abs(y)
    while ax > (1 << 40) or ay > (1 << 40):
        ax >>= 1
        ay >>= 1
    lo, hi = 0, 9000
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _TRIG[mid] * ax <= _TRIG[9000 - mid] * ay:
            lo = mid
        else:
            hi = mid - 1
    if lo < 9000:
        f0 = _TRIG[9000 - lo] * ay - _TRIG[lo] * ax
        f1 = _TRIG[lo + 1] * ax - _TRIG[9000 - lo - 1] * ay
        if f1 < f0:
            lo += 1
    a = lo
    if x < 0 and y >= 0:
        a = 18000 - a
    elif x < 0 and y < 0:
        a = 18000 + a
    elif x >= 0 and y < 0:
        a = 36000 - a
    return norm_angle(a)


def isin_raw(a: int) -> int:
    a = norm_angle(a)
    if a <= 9000:
        v = _TRIG[a]
    elif a <= 18000:
        v = _TRIG[18000 - a]
    elif a <= 27000:
        v = -_TRIG[a - 18000]
    else:
        v = -_TRIG[36000 - a]
    return rdiv(v, 1000)


def icos_face(a: int) -> int:
    return isin_raw(a + 9000)


def isin_face(a: int) -> int:
    return isin_raw(a)


MASK64 = (1 << 64) - 1


class SplitMix64:
    def __init__(self, seed: int):
        self.s = seed & MASK64

    def next(self) -> int:
        self.s = (self.s + 0x9E3779B97F4A7C15) & MASK64
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return (z ^ (z >> 31)) & MASK64

    def range(self, lo: int, hi: int) -> int:
        return lo + (self.next() % (hi - lo + 1))


# ------------------------------------------------------------------ Config & Map

@dataclass
class Config:
    mode: int = 0
    steps: int = 800
    delay: int = 4
    body_r: int = 400
    run_v: int = 250
    acc: int = 250
    dart_r: int = 320
    dart_v: int = 900
    dart_dec: int = 50
    dart_vmin: int = 200
    range: int = 7200
    dart_hang: int = 3
    ret_v0: int = 150
    ret_acc: int = 80
    ret_v: int = 900
    catch_r: int = 600
    pick_r: int = 600
    throw_pre: int = 2
    throw_post: int = 2
    throw_move: int = 50
    slash_pre: int = 2
    slash_post: int = 6
    slash_reach: int = 1500
    slash_cos: int = 500
    kick_pre: int = 2
    kick_post: int = 5
    kick_reach: int = 1500
    kick_cos: int = 500
    kick_v: int = 600
    kick_keep: int = 800
    kick_stun: int = 12
    dash_v: int = 750
    dash_pre: int = 2
    dash_t: int = 4
    dash_post: int = 2
    dash_cd: int = 20
    see_r: int = 2500
    expose: int = 20
    col_start: int = 240
    col_every: int = 30
    col_warn: int = 30
    recall: int = 1
    recall_pre: int = 12
    recall_v: int = 900
    recall_wall: int = 1
    block: int = 1
    block_cos: int = 940
    slash_miss: int = -1
    clash: int = 1
    dash_slash: int = 1
    msg_max: int = 65535
    spawn_jit: int = 1000

    def nplayers(self) -> int:
        return MODE_PLAYERS[iclamp(self.mode, 0, 2)]

    def cfg_line(self) -> str:
        items = [
            ("MODE", self.mode), ("STEPS", self.steps), ("DELAY", self.delay),
            ("BODY_R", self.body_r), ("RUN_V", self.run_v), ("ACC", self.acc),
            ("DART_R", self.dart_r), ("DART_V", self.dart_v), ("DART_DEC", self.dart_dec), ("DART_VMIN", self.dart_vmin),
            ("RANGE", self.range), ("DART_HANG", self.dart_hang), ("RET_V0", self.ret_v0), ("RET_ACC", self.ret_acc), ("RET_V", self.ret_v),
            ("CATCH_R", self.catch_r), ("PICK_R", self.pick_r),
            ("THROW_PRE", self.throw_pre), ("THROW_POST", self.throw_post), ("THROW_MOVE", self.throw_move),
            ("SLASH_PRE", self.slash_pre), ("SLASH_POST", self.slash_post), ("SLASH_REACH", self.slash_reach), ("SLASH_COS", self.slash_cos),
            ("KICK_PRE", self.kick_pre), ("KICK_POST", self.kick_post), ("KICK_REACH", self.kick_reach), ("KICK_COS", self.kick_cos),
            ("KICK_V", self.kick_v), ("KICK_KEEP", self.kick_keep), ("KICK_STUN", self.kick_stun),
            ("DASH_V", self.dash_v), ("DASH_PRE", self.dash_pre), ("DASH_T", self.dash_t), ("DASH_POST", self.dash_post), ("DASH_CD", self.dash_cd),
            ("SEE_R", self.see_r), ("EXPOSE", self.expose),
            ("COL_START", self.col_start), ("COL_EVERY", self.col_every), ("COL_WARN", self.col_warn),
            ("RECALL", self.recall), ("RECALL_PRE", self.recall_pre), ("RECALL_V", self.recall_v), ("RECALL_WALL", self.recall_wall),
            ("BLOCK", self.block), ("BLOCK_COS", self.block_cos), ("SLASH_MISS", self.slash_miss),
            ("CLASH", self.clash), ("DASH_SLASH", self.dash_slash),
            ("MSG_MAX", self.msg_max), ("SPAWN_JIT", self.spawn_jit),
        ]
        return " ".join(f"{k}={v}" for k, v in items)


@dataclass
class DartMap:
    nx: int = 0
    ny: int = 0
    name: str = ""
    title: str = ""
    theme: str = "meadow"
    c: List[int] = field(default_factory=list)
    w: List[int] = field(default_factory=list)
    nwave: int = 0
    modes: List[bool] = field(default_factory=lambda: [False, False, False])
    spx: List[List[int]] = field(default_factory=lambda: [[0] * MAXP for _ in range(3)])
    spy: List[List[int]] = field(default_factory=lambda: [[0] * MAXP for _ in range(3)])

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.nx and 0 <= y < self.ny

    def at(self, x: int, y: int) -> int:
        return self.c[y * self.nx + x] if self.inside(x, y) else C_PIT

    def wave(self, x: int, y: int) -> int:
        return self.w[y * self.nx + x] if self.inside(x, y) else -2

    def width(self) -> int:
        return self.nx * CELL

    def height(self) -> int:
        return self.ny * CELL


def wave_char_value(ch: str) -> int:
    if "0" <= ch <= "9":
        return ord(ch) - ord("0")
    if "a" <= ch <= "z":
        return 10 + ord(ch) - ord("a")
    return -1


def wave_char(w: int) -> str:
    if w < 0:
        return "."
    return chr(ord("0") + w) if w < 10 else chr(ord("a") + (w - 10))


def parse_meters(s: str) -> int:
    neg = s.startswith("-")
    if s and s[0] in "+-":
        s = s[1:]
    if "." in s:
        ip_s, fp_s = s.split(".", 1)
        fp_s = (fp_s + "000")[:3]
    else:
        ip_s, fp_s = s, "000"
    val = int(ip_s or "0") * 1000 + int(fp_s)
    return -val if neg else val


def parse_map(text: str) -> DartMap:
    M = DartMap()
    lines = [ln.rstrip("\r") for ln in text.splitlines()]
    li = 0
    have_wave = False
    while li < len(lines):
        L = lines[li].strip()
        if not L:
            li += 1
            continue
        if L.startswith("//"):
            comment = L[2:].strip()
            if comment.startswith("TITLE "):
                M.title = comment[6:].strip()
            elif comment.startswith("THEME "):
                M.theme = comment[6:].strip()
            li += 1
            continue
        wd = L.split()
        key = wd[0]
        if key == "NAME":
            M.name = wd[1] if len(wd) > 1 else ""
        elif key == "MODES":
            for tok in wd[1:]:
                M.modes[int(tok)] = True
        elif key == "SPAWN":
            md = int(wd[1])
            for k in range(MODE_PLAYERS[md]):
                M.spx[md][k] = parse_meters(wd[2 + 2 * k])
                M.spy[md][k] = parse_meters(wd[3 + 2 * k])
        elif key == "GRID":
            nx = int(wd[1])
            ny = int(wd[2]) if len(wd) >= 3 else nx
            M.nx, M.ny = nx, ny
            M.c = [C_FLOOR] * (nx * ny)
            cmap = {".": C_FLOOR, "#": C_WALL, "~": C_PIT, '"': C_GRASS}
            for y in range(ny):
                row = lines[li + 1 + y]
                for x in range(nx):
                    M.c[y * nx + x] = cmap[row[x]]
            li += ny
        elif key == "COLLAPSE":
            M.w = [-1] * (M.nx * M.ny)
            for y in range(M.ny):
                row = lines[li + 1 + y]
                for x in range(M.nx):
                    M.w[y * M.nx + x] = wave_char_value(row[x])
            li += M.ny
            have_wave = True
        li += 1

    if not have_wave:
        M.w = [-1] * (M.nx * M.ny)
        keep = (min(M.nx, M.ny) * CELL) // 2000 - 1
        for y in range(M.ny):
            for x in range(M.nx):
                r = (min(x, y, M.nx - 1 - x, M.ny - 1 - y) * CELL) // 1000
                M.w[y * M.nx + x] = -1 if r >= keep else r
    M.nwave = max([0] + [v + 1 for v in M.w])
    return M


def wave_fall_step(cf: Config, w: int) -> int:
    if w == -2:
        return 0
    if w < 0:
        return -1
    return cf.col_start + w * cf.col_every


def cell_at_step(cf: Config, M: DartMap, x: int, y: int, t: int) -> int:
    if not M.inside(x, y):
        return C_PIT
    f = wave_fall_step(cf, M.wave(x, y))
    if f >= 0 and t >= f:
        return C_PIT
    return M.at(x, y)


def cell_index(v: int) -> int:
    return fdiv(v, CELL)


def cell_of_point(cf: Config, M: DartMap, x: int, y: int, t: int) -> int:
    ax, ay = cell_index(x), cell_index(y)
    ex, ey = (x % CELL == 0), (y % CELL == 0)
    c0 = None
    for i in (0, 1) if ex else (0,):
        for j in (0, 1) if ey else (0,):
            ct = cell_at_step(cf, M, ax - i, ay - j, t)
            if c0 is None:
                c0 = ct
            elif ct != c0:
                return C_FLOOR
    return c0 if c0 is not None else C_PIT


def live_map(cf: Config, M: DartMap, t: int) -> DartMap:
    L = DartMap(
        nx=M.nx, ny=M.ny, name=M.name, title=M.title, theme=M.theme,
        c=[cell_at_step(cf, M, x, y, t) for y in range(M.ny) for x in range(M.nx)],
        w=M.w, nwave=M.nwave, modes=M.modes, spx=M.spx, spy=M.spy,
    )
    return L


def collapse_state(cf: Config, M: DartMap, t: int) -> Tuple[int, int]:
    fallen, warn = 0, -1
    for k in range(M.nwave):
        f = wave_fall_step(cf, k)
        if t >= f:
            fallen = k + 1
        elif t >= f - cf.col_warn and warn < 0:
            warn = k
    return fallen, warn


def seat_sym(mode: int, k: int) -> int:
    if mode == 1:
        return (0, 1, 3, 2)[k & 3]
    if mode == 0:
        return 3 if k == 1 else 0
    return 3 if k >= 4 else 0


def sym_point(W: int, H: int, k: int, x: int, y: int) -> Tuple[int, int]:
    return (W - x if (k & 1) else x), (H - y if (k & 2) else y)


def seg_wall(M: DartMap, x0: int, y0: int, x1: int, y1: int) -> Tuple[bool, int, int]:
    dx, dy = x1 - x0, y1 - y0
    if dx == 0 and dy == 0:
        return False, x1, y1
    gx0 = max(0, cell_index(min(x0, x1)) - 1)
    gx1 = min(M.nx - 1, cell_index(max(x0, x1)) + 1)
    gy0 = max(0, cell_index(min(y0, y1)) - 1)
    gy1 = min(M.ny - 1, cell_index(max(y0, y1)) + 1)

    found = False
    bn, bd, baxes = 0, 1, 0

    for gy in range(gy0, gy1 + 1):
        for gx in range(gx0, gx1 + 1):
            if M.at(gx, gy) != C_WALL:
                continue
            bx0, by0 = gx * CELL, gy * CELL
            bx1, by1 = bx0 + CELL, by0 + CELL
            # X slab
            if dx == 0:
                if x0 < bx0 or x0 > bx1:
                    continue
                sx_inf, sx_en, sx_ed, sx_xn, sx_xd = True, 0, 1, 0, 1
            elif dx > 0:
                sx_inf, sx_en, sx_ed, sx_xn, sx_xd = False, bx0 - x0, dx, bx1 - x0, dx
            else:
                sx_inf, sx_en, sx_ed, sx_xn, sx_xd = False, x0 - bx1, -dx, x0 - bx0, -dx
            # Y slab
            if dy == 0:
                if y0 < by0 or y0 > by1:
                    continue
                sy_inf, sy_en, sy_ed, sy_xn, sy_xd = True, 0, 1, 0, 1
            elif dy > 0:
                sy_inf, sy_en, sy_ed, sy_xn, sy_xd = False, by0 - y0, dy, by1 - y0, dy
            else:
                sy_inf, sy_en, sy_ed, sy_xn, sy_xd = False, y0 - by1, -dy, y0 - by0, -dy

            if sx_inf:
                inn, ind, outn, outd, axes = sy_en, sy_ed, sy_xn, sy_xd, 2
            elif sy_inf:
                inn, ind, outn, outd, axes = sx_en, sx_ed, sx_xn, sx_xd, 1
            else:
                if sx_en * sy_ed < sy_en * sx_ed:
                    inn, ind, axes = sy_en, sy_ed, 2
                elif sy_en * sx_ed < sx_en * sy_ed:
                    inn, ind, axes = sx_en, sx_ed, 1
                else:
                    inn, ind, axes = sx_en, sx_ed, 3
                if sx_xn * sy_xd < sy_xn * sx_xd:
                    outn, outd = sx_xn, sx_xd
                else:
                    outn, outd = sy_xn, sy_xd

            if inn <= 0:
                continue
            if ind < inn:  # 1 < inn/ind
                continue
            if outn * ind < inn * outd:
                continue

            if not found or inn * bd < bn * ind:
                found = True
                bn, bd, baxes = inn, ind, axes
            elif not (bn * ind < inn * bd):
                baxes |= axes

    if not found:
        return False, x1, y1
    hx = x0 + rdiv(dx * bn, bd)
    hy = y0 + rdiv(dy * bn, bd)
    if baxes & 1:
        hx -= 1 if dx > 0 else -1
    if baxes & 2:
        hy -= 1 if dy > 0 else -1
    return True, hx, hy


def wall_between(M: DartMap, x0: int, y0: int, x1: int, y1: int) -> bool:
    hit, _, _ = seg_wall(M, x0, y0, x1, y1)
    return hit


def push_out_walls(M: DartMap, r: int, x: int, y: int, vx: int, vy: int) -> Tuple[int, int, int, int]:
    r2 = r * r
    for _ in range(4):
        cx, cy = cell_index(x), cell_index(y)
        d2s = [-1] * 9
        best = -1
        for i in range(9):
            gx = cx - 1 + (i % 3)
            gy = cy - 1 + (i // 3)
            if not M.inside(gx, gy) or M.at(gx, gy) != C_WALL:
                continue
            qx = iclamp(x, gx * CELL, (gx + 1) * CELL)
            qy = iclamp(y, gy * CELL, (gy + 1) * CELL)
            d2 = (x - qx) * (x - qx) + (y - qy) * (y - qy)
            if d2 >= r2:
                continue
            d2s[i] = d2
            if best < 0 or d2 < best:
                best = d2
        if best < 0:
            break
        pushes: List[Tuple[int, int, int, int]] = []
        for i in range(9):
            if d2s[i] != best:
                continue
            gx = cx - 1 + (i % 3)
            gy = cy - 1 + (i // 3)
            bx0, by0 = gx * CELL, gy * CELL
            bx1, by1 = bx0 + CELL, by0 + CELL

            def add_push(nx_: int, ny_: int, pen: int):
                px_ = rdiv(nx_ * pen, UNIT)
                py_ = rdiv(ny_ * pen, UNIT)
                tup = (px_, py_, nx_, ny_)
                if tup not in pushes:
                    pushes.append(tup)

            if best == 0:
                l, rr, u, dn = x - bx0, bx1 - x, y - by0, by1 - y
                mn = min(l, rr, u, dn)
                if mn == l:
                    add_push(-UNIT, 0, l + r)
                if mn == rr:
                    add_push(UNIT, 0, rr + r)
                if mn == u:
                    add_push(0, -UNIT, u + r)
                if mn == dn:
                    add_push(0, UNIT, dn + r)
            else:
                qx = iclamp(x, bx0, bx1)
                qy = iclamp(y, by0, by1)
                _, nx_, ny_ = scale_to(x - qx, y - qy, UNIT)
                add_push(nx_, ny_, r - isqrt(best))

        for px_, py_, _, _ in pushes:
            x += px_
            y += py_
        for _, _, nx_, ny_ in pushes:
            vn = vx * nx_ + vy * ny_
            if vn < 0:
                vx -= rdiv(vn * nx_, UNIT * UNIT)
                vy -= rdiv(vn * ny_, UNIT * UNIT)
    return x, y, vx, vy


def move_body(M: DartMap, r: int, x: int, y: int, vx: int, vy: int) -> Tuple[int, int, int, int]:
    L = ilen(vx, vy)
    ns = max(1, (L + 249) // 250)
    for i in range(1, ns + 1):
        x += rdiv(vx * i, ns) - rdiv(vx * (i - 1), ns)
        y += rdiv(vy * i, ns) - rdiv(vy * (i - 1), ns)
        x, y, vx, vy = push_out_walls(M, r, x, y, vx, vy)
    return x, y, vx, vy


def circle_hits_wall(M: DartMap, r: int, x: int, y: int) -> bool:
    cx, cy = cell_index(x), cell_index(y)
    r2 = r * r
    for gy in range(cy - 1, cy + 2):
        for gx in range(cx - 1, cx + 2):
            if not M.inside(gx, gy) or M.at(gx, gy) != C_WALL:
                continue
            qx = iclamp(x, gx * CELL, (gx + 1) * CELL)
            qy = iclamp(y, gy * CELL, (gy + 1) * CELL)
            if (x - qx) * (x - qx) + (y - qy) * (y - qy) < r2:
                return True
    return False


def seg_near_origin(ax: int, ay: int, bx: int, by: int, R: int) -> bool:
    dx, dy = bx - ax, by - ay
    dd = dx * dx + dy * dy
    R2 = R * R
    if ax * ax + ay * ay <= R2 or bx * bx + by * by <= R2:
        return True
    if dd == 0:
        return False
    tnum = -(ax * dx + ay * dy)
    if tnum <= 0 or tnum >= dd:
        return False
    cr = ax * dy - ay * dx
    return cr * cr <= R2 * dd


# ------------------------------------------------------------------ Entities

@dataclass
class Action:
    mx: int = 0
    my: int = 0
    act: int = 0
    ax: int = 0
    ay: int = 0
    msg: int = 0
    ok: bool = True


def parse_action(line: Optional[str], cf: Config) -> Action:
    if line is None or "\x00" in line or len(line) > 1000:
        return Action(ok=False)
    parts = line.strip().split()
    if len(parts) != 6:
        return Action(ok=False)
    try:
        vals = [int(tok) for tok in parts]
    except ValueError:
        return Action(ok=False)
    B = 1000000
    mx, my, act, ax, ay, msg = vals
    if not (-B <= mx <= B and -B <= my <= B and 0 <= act <= 4 and -B <= ax <= B and -B <= ay <= B and 0 <= msg <= cf.msg_max):
        return Action(ok=False)
    return Action(mx=mx, my=my, act=act, ax=ax, ay=ay, msg=msg, ok=True)


@dataclass
class PlayerState:
    alive: int = 1
    vis: int = 1
    x: int = 0
    y: int = 0
    vx: int = 0
    vy: int = 0
    face: int = 0
    st: int = S_FREE
    timer: int = 0
    ax: int = 0
    ay: int = 0
    cd: int = 0
    expose: int = 0
    kills: int = 0
    msg: int = 0
    team: int = -1
    dashing: int = 0
    kicked_by: int = -1
    kick_t: int = -1
    dead_t: int = -1
    cause: int = K_NONE
    killer: int = -1
    px: int = 0
    py: int = 0
    mvx: int = 0
    mvy: int = 0
    retired: int = 0
    dash_pit: int = 0
    n_throw: int = 0
    n_slash: int = 0
    n_kick: int = 0
    n_dash: int = 0
    n_recall: int = 0
    n_block: int = 0
    n_clash: int = 0

    def clone(self) -> "PlayerState":
        return PlayerState(**self.__dict__)


@dataclass
class DartState:
    st: int = D_HAND
    x: int = 0
    y: int = 0
    vx: int = 0
    vy: int = 0
    left: int = 0
    age: int = 0
    hits: int = 0
    bent: int = 0
    ldir: int = 0

    def clone(self) -> "DartState":
        return DartState(**self.__dict__)


def dart_step_len(cf: Config, D: DartState) -> int:
    if D.st == D_OUT:
        return max(cf.dart_vmin, cf.dart_v - D.age * cf.dart_dec)
    if D.st == D_BACK:
        return 0 if D.age < cf.dart_hang else min(cf.ret_v, cf.ret_v0 + (D.age - cf.dart_hang) * cf.ret_acc)
    if D.st == D_CALL:
        return min(cf.recall_v, cf.ret_v0 + D.age * cf.ret_acc)
    return 0


# ------------------------------------------------------------------ Game Core

class BoomerangGame:
    def __init__(self, cf: Config, game_map: DartMap, seed: int = 0):
        self.cf = cf
        self.seed = seed
        self.map = game_map
        self.n = cf.nplayers()
        self.t = 0
        self.over = False
        self.winner = -2
        self.live: Optional[DartMap] = None
        self.live_fallen = -1
        self.spx = [0] * self.n
        self.spy = [0] * self.n
        self.p: List[PlayerState] = []
        self.d: List[DartState] = []
        self.step_events: List[Dict] = []
        self.all_events: List[Dict] = []

        self._init_players()
        self.hist_len = iclamp(cf.delay, 0, MAX_DELAY) + 1
        self.hist: List[Optional[Tuple[int, List[PlayerState], List[DartState], List[int]]]] = [None] * self.hist_len
        self._snapshot()

    def LM(self) -> DartMap:
        fallen, _ = collapse_state(self.cf, self.map, self.t)
        if self.live is None or fallen != self.live_fallen:
            self.live = self.map if fallen == 0 else live_map(self.cf, self.map, self.t)
            self.live_fallen = fallen
        return self.live

    def _jitter_spawns(self):
        md = iclamp(self.cf.mode, 0, 2)
        for k in range(self.n):
            self.spx[k] = self.map.spx[md][k]
            self.spy[k] = self.map.spy[md][k]
        if self.seed == 0 or self.cf.spawn_jit <= 0:
            return
        rng = SplitMix64((self.seed * 0x9E3779B97F4A7C15 + 0x51ED270B27C6F3A1) & MASK64)
        W, H = self.map.width(), self.map.height()
        for _ in range(32):
            dx = rng.range(-self.cf.spawn_jit, self.cf.spawn_jit)
            dy = rng.range(-self.cf.spawn_jit, self.cf.spawn_jit)
            tx = [0] * self.n
            ty = [0] * self.n
            ok = True
            for k in range(self.n):
                ox, oy = sym_point(0, 0, seat_sym(md, k), dx, dy)
                tx[k] = self.map.spx[md][k] + ox
                ty[k] = self.map.spy[md][k] + oy
                ct = cell_of_point(self.cf, self.map, tx[k], ty[k], 0)
                if (
                    (ct != C_FLOOR and ct != C_GRASS)
                    or circle_hits_wall(self.map, self.cf.body_r, tx[k], ty[k])
                    or tx[k] <= 0 or ty[k] <= 0 or tx[k] >= W or ty[k] >= H
                ):
                    ok = False
                    break
            if ok:
                self.spx = tx
                self.spy = ty
                return

    def _init_players(self):
        self._jitter_spawns()
        W, H = self.map.width(), self.map.height()
        self.p = []
        self.d = []
        for k in range(self.n):
            P = PlayerState()
            P.x = P.px = self.spx[k]
            P.y = P.py = self.spy[k]
            P.team = k if self.cf.mode in (M_DUEL, M_FFA) else (0 if k < 4 else 1)
            P.face = iatan2(H // 2 - P.y, W // 2 - P.x)
            D = DartState(st=D_HAND, x=P.x, y=P.y)
            self.p.append(P)
            self.d.append(D)

    def mates(self, a: int, b: int) -> bool:
        return self.p[a].team == self.p[b].team

    def in_grass(self, k: int) -> bool:
        P = self.p[k]
        return bool(P.alive) and cell_of_point(self.cf, self.map, P.x, P.y, self.t) == C_GRASS

    def can_see(self, viewer: int, k: int) -> bool:
        if viewer == k or self.mates(viewer, k):
            return True
        P = self.p[k]
        if not P.alive or P.expose > 0 or not self.in_grass(k):
            return True
        ds = self.d[k].st
        if dart_flying(ds) or ds == D_RISE:
            return True
        dx = P.x - self.p[viewer].x
        dy = P.y - self.p[viewer].y
        return dx * dx + dy * dy <= self.cf.see_r * self.cf.see_r

    def _vis_mask(self, k: int) -> int:
        mask = 0
        for v in range(self.n):
            if self.can_see(v, k):
                mask |= (1 << v)
        return mask

    def _snapshot(self):
        self.hist[self.t % self.hist_len] = (
            self.t,
            [P.clone() for P in self.p],
            [D.clone() for D in self.d],
            [self._vis_mask(k) for k in range(self.n)],
        )

    def protocol_header(self, seat: int, step_ms: int = 150, first_ms: int = 1500) -> str:
        lines = [
            "DART 2",
            f"CFG {self.cf.cfg_line()}",
            f"SEAT {seat} {self.n} {step_ms} {first_ms}",
            "TEAMS " + " ".join(str(self.p[i].team) for i in range(self.n)),
            f"MAP {self.map.nx} {self.map.ny} {CELL}",
        ]
        for y in range(self.map.ny):
            lines.append("".join(str(self.map.at(x, y)) for x in range(self.map.nx)))
        lines.append("WAVE")
        for y in range(self.map.ny):
            lines.append("".join(wave_char(self.map.wave(x, y)) for x in range(self.map.nx)))
        lines.append("SPAWN " + " ".join(f"{self.spx[i]} {self.spy[i]}" for i in range(self.n)))
        return "\n".join(lines) + "\n"

    def observe_text(self, seat: int) -> str:
        snap = None
        if self.cf.delay > 0:
            tt = max(0, self.t - self.cf.delay)
            cand = self.hist[tt % self.hist_len]
            if cand is not None and cand[0] == tt:
                snap = cand

        lines = [str(self.t)]
        for k in range(self.n):
            old = snap is not None and k != seat
            P = snap[1][k] if old else self.p[k]
            see = bool((snap[3][k] >> seat) & 1) if old else self.can_see(seat, k)
            msg = self.p[k].msg if (k == seat or self.mates(seat, k)) else 0
            if see:
                lines.append(
                    f"{P.alive} 1 {P.x} {P.y} {P.vx} {P.vy} {P.face} {P.st} {P.timer} {P.ax} {P.ay} {P.cd} {P.expose} {P.kills} {msg}"
                )
            else:
                lines.append(f"{P.alive} 0 0 0 0 0 0 0 0 0 0 0 0 {P.kills} {msg}")

        for k in range(self.n):
            old = snap is not None and k != seat
            D = snap[2][k] if old else self.d[k]
            see = bool((snap[3][k] >> seat) & 1) if old else self.can_see(seat, k)
            if D.st == D_HAND and not see:
                lines.append(f"{D.st} 0 0 0 0 0 0")
            else:
                lines.append(f"{D.st} {D.x} {D.y} {D.vx} {D.vy} {D.left} {D.age}")

        return "\n".join(lines) + "\n"

    def dash_moving(self, P: PlayerState) -> bool:
        return P.st == S_DASH and self.cf.dash_post < P.timer <= self.cf.dash_t + self.cf.dash_post

    def _ev(self, kind: str, **kw):
        e = {"t": self.t, "kind": kind, **kw}
        self.step_events.append(e)
        self.all_events.append(e)

    def _set_state(self, P: PlayerState, st: int, timer: int):
        if timer <= 0:
            P.st = S_FREE
            P.timer = 0
            P.ax = P.ay = 0
        else:
            P.st = st
            P.timer = timer

    def retire(self, k: int):
        P = self.p[k]
        P.retired = 1
        if P.st in (S_THROW, S_SLASH, S_KICK, S_RECALL):
            if self.d[k].st == D_RISE:
                self.d[k].st = D_GROUND
                self.d[k].left = 0
            P.st = S_FREE
            P.timer = 0
            P.ax = P.ay = 0
        if P.st not in (S_DASH, S_STUN):
            P.vx = P.vy = 0

    def _start_action(self, k: int, a: Action):
        P = self.p[k]
        D = self.d[k]
        cf = self.cf
        if P.st == S_RECALL and (a.mx or a.my or (a.act != A_NONE and a.act != A_RECALL)):
            P.st = S_FREE
            P.timer = 0
            D.st = D_GROUND
            D.left = 0
            if a.act == A_RECALL:
                return
        if cf.dash_slash and a.act == A_MELEE and P.st == S_DASH and self.dash_moving(P):
            P.st = S_FREE
            P.timer = 0
        if a.act == A_NONE or P.st != S_FREE:
            return
        if a.act == A_RECALL:
            if cf.recall and D.st == D_GROUND:
                P.st = S_RECALL
                P.timer = cf.recall_pre
                D.st = D_RISE
                D.left = cf.recall_pre
                D.vx = D.vy = 0
                P.expose = max(P.expose, cf.expose)
                P.n_recall += 1
            return
        if a.act == A_DASH and P.cd > 0:
            return
        if a.act == A_THROW and D.st != D_HAND:
            return
        ok, ux, uy = scale_to(a.ax, a.ay, UNIT)
        if not ok:
            ux = icos_face(P.face)
            uy = isin_face(P.face)
        P.ax, P.ay = ux, uy
        P.face = iatan2(uy, ux)
        P.expose = max(P.expose, cf.expose)
        if a.act == A_THROW:
            P.st = S_THROW
            P.timer = cf.throw_pre
            P.n_throw += 1
        elif a.act == A_MELEE:
            slash = D.st == D_HAND
            P.st = S_SLASH if slash else S_KICK
            P.timer = cf.slash_pre if slash else cf.kick_pre
            if slash:
                P.n_slash += 1
            else:
                P.n_kick += 1
        elif a.act == A_DASH:
            P.st = S_DASH
            P.timer = cf.dash_pre + cf.dash_t + cf.dash_post
            P.cd = cf.dash_cd
            P.dash_pit = 0
            P.n_dash += 1

    def step(self, actions: List[Action]):
        if self.over:
            return
        self.step_events = []
        cf = self.cf
        m = self.LM()
        kick_protected = [self.p[k].st == S_STUN or (self.p[k].st == S_FREE and self.p[k].timer > 0) for k in range(self.n)]

        # 0. Start positions
        for k in range(self.n):
            self.p[k].px = self.p[k].x
            self.p[k].py = self.p[k].y

        # 1. Intake actions
        for k in range(self.n):
            P = self.p[k]
            P.mvx = P.mvy = 0
            if not P.alive:
                continue
            a = actions[k]
            if P.st != S_STUN:
                P.kicked_by = -1
            if P.retired and P.st not in (S_DASH, S_STUN):
                P.vx = P.vy = 0
            if not a.ok or P.retired:
                a = Action()
            P.msg = a.msg
            P.mvx, P.mvy = a.mx, a.my
            self._start_action(k, a)

        # 2. Movement
        for k in range(self.n):
            P = self.p[k]
            if not P.alive:
                continue
            P.dashing = 0
            if P.st == S_DASH and self.dash_moving(P):
                vx = rdiv(P.ax * cf.dash_v, UNIT)
                vy = rdiv(P.ay * cf.dash_v, UNIT)
                P.x, P.y, vx, vy = move_body(m, cf.body_r, P.x, P.y, vx, vy)
                P.dashing = 1 if P.timer > cf.dash_post + 1 else 0
                if cell_of_point(cf, m, P.x, P.y, self.t) == C_PIT:
                    P.dash_pit = 1
                if P.timer == cf.dash_post + 1:
                    P.vx = rdiv(vx * cf.run_v, max(1, cf.dash_v))
                    P.vy = rdiv(vy * cf.run_v, max(1, cf.dash_v))
                    P.dash_pit = 0
                else:
                    P.vx, P.vy = vx, vy
                continue
            if P.st == S_STUN:
                P.x, P.y, vx, vy = move_body(m, cf.body_r, P.x, P.y, P.vx, P.vy)
                P.vx = rdiv(vx * cf.kick_keep, 1000)
                P.vy = rdiv(vy * cf.kick_keep, 1000)
                continue
            pct = 100 if P.st == S_FREE else (cf.throw_move if P.st in (S_THROW, S_THROWN) else 0)
            tvx = tvy = 0
            if pct > 0 and (P.mvx or P.mvy):
                L = ilen(P.mvx, P.mvy)
                sp = rdiv(cf.run_v * pct * min(L, 1000), 100 * 1000)
                _, tvx, tvy = scale_to(P.mvx, P.mvy, sp)
            dvx, dvy = cap_len(tvx - P.vx, tvy - P.vy, cf.acc)
            P.x, P.y, P.vx, P.vy = move_body(m, cf.body_r, P.x, P.y, P.vx + dvx, P.vy + dvy)
            if P.st == S_FREE and (P.vx or P.vy) and ilen(P.vx, P.vy) >= 20:
                P.face = iatan2(P.vy, P.vx)

        # 3. Body-body separation
        sx = [0] * self.n
        sy = [0] * self.n
        moved = False
        D2 = 2 * cf.body_r
        D2sq = D2 * D2
        for a in range(self.n):
            if not self.p[a].alive or self.p[a].dashing:
                continue
            for b in range(a + 1, self.n):
                if not self.p[b].alive or self.p[b].dashing:
                    continue
                dx = self.p[b].x - self.p[a].x
                dy = self.p[b].y - self.p[a].y
                dd = dx * dx + dy * dy
                if dd >= D2sq:
                    continue
                if dd == 0:
                    dx = self.p[b].px - self.p[a].px
                    dy = self.p[b].py - self.p[a].py
                    if not dx and not dy:
                        dx = self.spx[b] - self.spx[a]
                        dy = self.spy[b] - self.spy[a]
                dl = ilen(dx, dy)
                if not dl:
                    continue
                half = (D2 - isqrt(dd) + 1) // 2
                ux = rdiv(dx * half, dl)
                uy = rdiv(dy * half, dl)
                sx[a] -= ux
                sy[a] -= uy
                sx[b] += ux
                sy[b] += uy
                moved = True
        if moved:
            for k in range(self.n):
                if not sx[k] and not sy[k]:
                    continue
                ox, oy = self.p[k].x, self.p[k].y
                nx_, ny_, _, _ = move_body(m, cf.body_r, ox, oy, sx[k], sy[k])
                if not circle_hits_wall(m, cf.body_r, nx_, ny_):
                    self.p[k].x, self.p[k].y = nx_, ny_

        for k in range(self.n):
            if self.d[k].st == D_HAND:
                self.d[k].x = self.p[k].x
                self.d[k].y = self.p[k].y
                self.d[k].vx = self.p[k].x - self.p[k].px
                self.d[k].vy = self.p[k].y - self.p[k].py

        # 4. Timers (2 passes)
        dies = [False] * self.n
        dcause = [K_NONE] * self.n
        dkiller = [-1] * self.n

        def register_kill(victim: int, cause: int, killer: int):
            if not dies[victim]:
                dies[victim] = True
                dcause[victim] = cause
                dkiller[victim] = killer
                return
            rank = lambda c: 0 if c == K_SLASH else (1 if c == K_DART else 2)
            if rank(cause) < rank(dcause[victim]) or (
                rank(cause) == rank(dcause[victim]) and killer >= 0 and (dkiller[victim] < 0 or killer < dkiller[victim])
            ):
                dcause[victim] = cause
                dkiller[victim] = killer

        kick_vx = [0] * self.n
        kick_vy = [0] * self.n
        kick_by = [-1] * self.n
        blocked = [False] * self.n
        fire = [False] * self.n
        fresh = [False] * self.n

        for ps in (0, 1):
            for k in range(self.n):
                P = self.p[k]
                if ps == 0:
                    if not P.alive or P.st == S_FREE:
                        continue
                    if P.st == S_RECALL and self.d[k].st == D_RISE:
                        self.d[k].left = P.timer - 1
                    P.timer -= 1
                    if P.timer > 0:
                        continue
                    if P.st in (S_SLASH, S_KICK):
                        fire[k] = True
                        continue
                elif not fire[k]:
                    continue

                if P.st == S_RECALL:
                    D = self.d[k]
                    D.st = D_CALL
                    D.left = D.age = D.hits = D.bent = 0
                    D.ldir = iatan2(P.y - D.y, P.x - D.x)
                    self._ev("recall_fly", seat=k, x=D.x, y=D.y)
                    self._set_state(P, S_FREE, 0)
                elif P.st == S_THROW:
                    if circle_hits_wall(m, cf.body_r, P.x, P.y):
                        self._set_state(P, S_FREE, 0)
                        continue
                    D = self.d[k]
                    D.st = D_OUT
                    D.x, D.y = P.x, P.y
                    D.vx, D.vy = P.ax, P.ay
                    D.left = cf.range
                    D.age = D.hits = D.bent = 0
                    D.ldir = iatan2(P.ay, P.ax)
                    fresh[k] = True
                    self._set_state(P, S_THROWN, cf.throw_post)
                elif P.st in (S_SLASH, S_KICK):
                    slash = P.st == S_SLASH
                    reach = cf.slash_reach if slash else cf.kick_reach
                    cs = cf.slash_cos if slash else cf.kick_cos
                    nh = 0
                    for q in range(self.n):
                        if q == k or not self.p[q].alive:
                            continue
                        if not slash and kick_protected[q]:
                            continue
                        dx = self.p[q].x - P.x
                        dy = self.p[q].y - P.y
                        dd = dx * dx + dy * dy
                        if dd > reach * reach:
                            continue
                        dl = isqrt(dd)
                        if dl > cf.body_r and (dx * P.ax + dy * P.ay) * 1000 < cs * dl * UNIT:
                            continue
                        if wall_between(m, P.x, P.y, self.p[q].x, self.p[q].y):
                            continue
                        nh += 1
                        if slash:
                            register_kill(q, K_SLASH, k)
                        else:
                            ok, ux, uy = scale_to(dx, dy, cf.kick_v)
                            if not ok:
                                _, ux, uy = scale_to(P.ax, P.ay, cf.kick_v)
                            kick_vx[q] += ux
                            kick_vy[q] += uy
                            if kick_by[q] < 0:
                                kick_by[q] = k
                            self._ev("kick_hit", actor=k, target=q, x=self.p[q].x, y=self.p[q].y)
                    if slash and cf.block:
                        for j in range(self.n):
                            if j == k or blocked[j] or not dart_flying(self.d[j].st):
                                continue
                            dx = self.d[j].x - P.x
                            dy = self.d[j].y - P.y
                            dd = dx * dx + dy * dy
                            if dd > cf.slash_reach * cf.slash_reach:
                                continue
                            dl = isqrt(dd)
                            if dl > 0 and (dx * P.ax + dy * P.ay) * 1000 < cf.block_cos * dl * UNIT:
                                continue
                            if wall_between(m, P.x, P.y, self.d[j].x, self.d[j].y):
                                continue
                            blocked[j] = True
                            nh += 1
                            P.n_block += 1
                            self._ev("block", actor=k, dart=j, x=self.d[j].x, y=self.d[j].y)
                    self._ev("swing", actor=k, slash=slash, hits=nh, x=P.x, y=P.y, ax=P.ax, ay=P.ay)
                    post = cf.slash_post if slash else cf.kick_post
                    if slash and nh == 0 and cf.slash_miss >= 0:
                        post = cf.slash_miss
                    self._set_state(P, S_SLASHED if slash else S_KICKED, post)
                elif P.st == S_STUN:
                    self._set_state(P, S_FREE, 2)
                else:
                    self._set_state(P, S_FREE, 0)

        # 5. Dart movement & Clash
        mv = [
            {"on": False, "x0": 0, "y0": 0, "x1": 0, "y1": 0, "wall": False, "reach": False, "clash": False, "cn": 0, "cd": 1, "with": -1}
            for _ in range(self.n)
        ]
        for k in range(self.n):
            D = self.d[k]
            O = self.p[k]
            if blocked[k]:
                D.st = D_GROUND
                D.vx = D.vy = D.left = D.age = 0
                continue
            if not dart_flying(D.st) or fresh[k]:
                continue
            M5 = mv[k]
            M5["on"] = True
            call = D.st == D_CALL
            spd = dart_step_len(cf, D)
            x0, y0 = D.x, D.y
            D.age += 1
            if D.st == D_OUT:
                m1 = min(spd, D.left)
                x1 = x0 + rdiv(D.vx * m1, UNIT)
                y1 = y0 + rdiv(D.vy * m1, UNIT)
                D.left -= m1
            elif spd == 0:
                x1, y1 = x0, y0
            else:
                gx, gy = O.x - x0, O.y - y0
                gl = ilen(gx, gy)
                if gl <= spd:
                    x1, y1 = O.x, O.y
                    M5["reach"] = True
                else:
                    x1 = x0 + rdiv(gx * spd, gl)
                    y1 = y0 + rdiv(gy * spd, gl)
                if x1 != x0 or y1 != y0:
                    d_dir = iatan2(y1 - y0, x1 - x0)
                    D.bent += abs(norm_angle(d_dir - D.ldir + 18000) - 18000)
                    D.ldir = d_dir
            if call and cf.recall_wall:
                wall_hit, hx, hy = False, x1, y1
            else:
                wall_hit, hx, hy = seg_wall(m, x0, y0, x1, y1)
            M5["wall"] = wall_hit
            if wall_hit:
                x1, y1 = hx, hy
                M5["reach"] = False
            M5["x0"], M5["y0"], M5["x1"], M5["y1"] = x0, y0, x1, y1

        if cf.clash:
            R_clash = 2 * cf.dart_r
            R2_clash = R_clash * R_clash
            for a in range(self.n):
                if not mv[a]["on"]:
                    continue
                for b in range(a + 1, self.n):
                    if not mv[b]["on"]:
                        continue
                    ax = mv[a]["x0"] - mv[b]["x0"]
                    ay = mv[a]["y0"] - mv[b]["y0"]
                    bx = mv[a]["x1"] - mv[b]["x1"]
                    by = mv[a]["y1"] - mv[b]["y1"]
                    if ax * ax + ay * ay <= R2_clash:
                        continue
                    if not seg_near_origin(ax, ay, bx, by, R_clash):
                        continue
                    ddx, ddy = bx - ax, by - ay
                    dd = ddx * ddx + ddy * ddy
                    sn, sd = (iclamp(-(ax * ddx + ay * ddy), 0, dd), dd) if dd > 0 else (0, 1)
                    for j in (a, b):
                        Q = mv[j]
                        if not Q["clash"] or sn * Q["cd"] < Q["cn"] * sd:
                            Q["clash"] = True
                            Q["cn"] = sn
                            Q["cd"] = sd
                            Q["with"] = b if j == a else a
            for k in range(self.n):
                Q = mv[k]
                if not Q["clash"]:
                    continue
                Q["x1"] = Q["x0"] + rdiv((Q["x1"] - Q["x0"]) * Q["cn"], Q["cd"])
                Q["y1"] = Q["y0"] + rdiv((Q["y1"] - Q["y0"]) * Q["cn"], Q["cd"])
                Q["wall"] = False
                Q["reach"] = False

        R_hit = cf.body_r + cf.dart_r
        for k in range(self.n):
            if not mv[k]["on"]:
                continue
            D = self.d[k]
            O = self.p[k]
            M5 = mv[k]
            x0, y0, x1, y1 = M5["x0"], M5["y0"], M5["x1"], M5["y1"]
            for q in range(self.n):
                if q == k or not self.p[q].alive:
                    continue
                Q = self.p[q]
                if seg_near_origin(x0 - Q.px, y0 - Q.py, x1 - Q.x, y1 - Q.y, R_hit):
                    register_kill(q, K_DART, k)
                    D.hits += 1
            if D.st != D_OUT:
                D.vx, D.vy = x1 - x0, y1 - y0
            D.x, D.y = x1, y1
            if M5["wall"] or M5["clash"]:
                D.st = D_GROUND
                D.left = D.age = D.vx = D.vy = 0
                if M5["clash"]:
                    O.n_clash += 1
                    self._ev("clash", a=k, b=M5["with"], x=D.x, y=D.y)
                continue
            if D.st == D_OUT:
                if D.left <= 0:
                    D.st = D_BACK
                    D.left = D.age = 0
                    D.ldir = iatan2(-D.vy, -D.vx)
                    D.vx = D.vy = 0
                continue
            caught = M5["reach"] or (O.alive and seg_near_origin(x0 - O.px, y0 - O.py, x1 - O.x, y1 - O.y, cf.catch_r))
            if caught:
                if O.alive:
                    D.st = D_HAND
                    D.x, D.y = O.x, O.y
                else:
                    D.st = D_GONE

        # 6. Apply kick stun
        for q in range(self.n):
            if kick_by[q] < 0 or not self.p[q].alive:
                continue
            Q = self.p[q]
            Q.st = S_STUN
            Q.dashing = 0
            Q.dash_pit = 0
            Q.timer = cf.kick_stun
            Q.vx, Q.vy = cap_len(kick_vx[q], kick_vy[q], cf.kick_v)
            Q.ax = Q.ay = 0
            Q.kicked_by = kick_by[q]
            Q.kick_t = self.t
            Q.expose = max(Q.expose, cf.expose)
            if self.d[q].st == D_RISE:
                self.d[q].st = D_GROUND
                self.d[q].left = 0

        # 7. Pit fall check
        for k in range(self.n):
            P = self.p[k]
            if not P.alive or P.dashing or P.st == S_STUN:
                continue
            if cell_of_point(cf, m, P.x, P.y, self.t) == C_PIT:
                register_kill(k, K_FALL, P.kicked_by)

        # 8. Ground dart pickup
        pick_r2 = cf.pick_r * cf.pick_r
        for k in range(self.n):
            P = self.p[k]
            D = self.d[k]
            if not P.alive or D.st != D_GROUND or dies[k]:
                continue
            dx, dy = D.x - P.x, D.y - P.y
            if dx * dx + dy * dy <= pick_r2:
                D.st = D_HAND
                D.x, D.y = P.x, P.y

        # 9. Apply simultaneous eliminations
        for k in range(self.n):
            if not dies[k]:
                continue
            P = self.p[k]
            P.alive = 0
            P.st = S_DEAD
            P.timer = P.vx = P.vy = P.ax = P.ay = P.cd = 0
            P.dead_t = self.t
            P.cause = dcause[k]
            P.killer = dkiller[k]
            if self.d[k].st == D_HAND:
                self.d[k].st = D_GONE
            elif self.d[k].st == D_RISE:
                self.d[k].st = D_GROUND
                self.d[k].left = 0
            kr = dkiller[k]
            if kr >= 0 and kr != k:
                self.p[kr].kills += 1
            self._ev("death", victim=k, cause=CAUSE_NAME[dcause[k]], killer=kr, x=P.x, y=P.y)

        for k in range(self.n):
            if not dart_flying(self.d[k].st):
                self.d[k].age = 0

        # 10. End-of-tick timers, collapse events, end check
        for k in range(self.n):
            if self.p[k].st == S_FREE and self.p[k].timer > 0:
                self.p[k].timer -= 1
            if self.p[k].expose > 0:
                self.p[k].expose -= 1
            if self.p[k].cd > 0:
                self.p[k].cd -= 1

        for r in range(self.map.nwave):
            f = wave_fall_step(cf, r)
            if f == self.t + 1:
                self._ev("collapse", wave=r)
            if f - cf.col_warn == self.t + 1:
                self._ev("warn", wave=r)

        self.t += 1
        self._check_over()
        self._snapshot()

    def _check_over(self):
        if self.cf.mode == M_TEAM:
            alive_t = [0, 0]
            for k in range(self.n):
                if self.p[k].alive:
                    alive_t[self.p[k].team & 1] += 1
            if alive_t[0] == 0 or alive_t[1] == 0:
                self.over = True
                self.winner = 0 if alive_t[0] else (1 if alive_t[1] else -1)
            elif self.t >= self.cf.steps:
                self.over = True
                self.winner = 0 if alive_t[0] > alive_t[1] else (1 if alive_t[1] > alive_t[0] else -1)
        else:
            alive_seats = [k for k in range(self.n) if self.p[k].alive]
            if len(alive_seats) <= 1 or self.t >= self.cf.steps:
                self.over = True
                self.winner = alive_seats[0] if len(alive_seats) == 1 else -1

    def ranks(self) -> List[int]:
        if self.cf.mode == M_TEAM:
            if self.winner == -1:
                return [1] * self.n
            return [1 if (self.p[k].team & 1) == self.winner else 2 for k in range(self.n)]
        res = [1] * self.n
        for k in range(self.n):
            mk = (1 << 40) if self.p[k].alive else self.p[k].dead_t
            better = sum(1 for q in range(self.n) if ((1 << 40) if self.p[q].alive else self.p[q].dead_t) > mk)
            res[k] = better + 1
        return res

    def scores(self) -> List[float]:
        """Exact official meow-ai-arena scoring per mode:
        - Duel (1v1): win=1.0, draw=0.5, loss=0.0
        - FFA (4P): placement pts (3,2,1,0 split evenly on ties) + 1.0 per kill
        - Team (4v4): win=1.0, draw=0.5, loss=0.0
        """
        if self.cf.mode == M_DUEL:
            if self.winner < 0:
                return [0.5, 0.5]
            return [1.0 if k == self.winner else 0.0 for k in range(self.n)]
        if self.cf.mode == M_TEAM:
            if self.winner < 0:
                return [0.5] * self.n
            return [1.0 if (self.p[k].team & 1) == self.winner else 0.0 for k in range(self.n)]
        # FFA 4-player
        ranks = self.ranks()
        base_pts = [max(0, self.n - 1 - i) for i in range(self.n)]  # [3, 2, 1, 0]
        scores = [0.0] * self.n
        for k in range(self.n):
            rk = ranks[k]
            tied_count = sum(1 for r in ranks if r == rk)
            # Slots occupied: rk-1 .. rk-1+tied_count-1
            slot_sum = sum(base_pts[i] for i in range(rk - 1, min(self.n, rk - 1 + tied_count)))
            scores[k] = round(slot_sum / tied_count + float(self.p[k].kills), 2)
        return scores
