"""Built-in Arena #1 package definition: Boomerang Brawl (回旋镖大作战).

Faithfully migrated from chen-006/meow-ai-arena Episode 11 (MIT License).
"""

BOOMERANG_MANIFEST = {
    "schema_version": "1.0",
    "slug": "boomerang",
    "name": "回旋镖大作战",
    "category": "action",
    "interaction_model": "realtime_tick",
    "submission_format": "polyglot_bot",
    "accepted_languages": ["python", "cpp"],
    "avatar_mode": "voxel",
    "leaderboard_schema": {
        "primary_label": "实力分",
        "primary_unit": "",
        "decimals": 1,
        "extra_columns": [
            {"key": "kills", "label": "总击杀", "agg": "sum", "unit": "", "decimals": 0},
        ],
    },
    "limits": {
        "max_code_bytes": 65536,
        "step_timeout_ms": 150,
        "first_step_timeout_ms": 1500,
        "max_memory_mb": 128,
        "max_steps": 800,
    },
    "modes": [
        {
            "key": "duel",
            "label": "1v1 决斗",
            "player_count": 2,
            "team_sizes": [1, 1],
            "rating_engine": "bradley_terry",
            "player_rating_engine": "elo",
            "scenario_label": "地图",
            "maps": ["twinlakes", "yinyang", "stonecircle", "skybridge", "ruins", "icefloes"],
            "scenarios": [
                {"key": "twinlakes", "label": "双湖 (twinlakes)", "group": "public"},
                {"key": "yinyang", "label": "阴阳 (yinyang)", "group": "public"},
                {"key": "stonecircle", "label": "石阵 (stonecircle)", "group": "hidden"},
                {"key": "skybridge", "label": "天桥 (skybridge)", "group": "hidden"},
                {"key": "ruins", "label": "古塔 (ruins)", "group": "hidden"},
                {"key": "icefloes", "label": "裂冰 (icefloes)", "group": "hidden"},
            ],
        },
        {
            "key": "ffa4",
            "label": "4人混战",
            "player_count": 4,
            "team_sizes": [1, 1, 1, 1],
            "rating_engine": "bradley_terry_ffa",
            "player_rating_engine": "ffa_elo",
            "scenario_label": "地图",
            "maps": ["twinlakes", "yinyang", "stonecircle", "skybridge", "ruins", "icefloes"],
            "scenarios": [
                {"key": "twinlakes", "label": "双湖 (twinlakes)", "group": "public"},
                {"key": "yinyang", "label": "阴阳 (yinyang)", "group": "public"},
                {"key": "stonecircle", "label": "石阵 (stonecircle)", "group": "hidden"},
                {"key": "skybridge", "label": "天桥 (skybridge)", "group": "hidden"},
                {"key": "ruins", "label": "古塔 (ruins)", "group": "hidden"},
                {"key": "icefloes", "label": "裂冰 (icefloes)", "group": "hidden"},
            ],
        },
        {
            "key": "team4v4",
            "label": "4v4 团战",
            "player_count": 8,
            "team_sizes": [4, 4],
            "rating_engine": "bradley_terry",
            "player_rating_engine": "elo",
            "scenario_label": "地图",
            "maps": ["hourglass", "canyon", "oldtown", "forest"],
            "scenarios": [
                {"key": "hourglass", "label": "沙漏 (hourglass)", "group": "public"},
                {"key": "canyon", "label": "峡谷 (canyon)", "group": "public"},
                {"key": "oldtown", "label": "老城 (oldtown)", "group": "hidden"},
                {"key": "forest", "label": "林地 (forest)", "group": "hidden"},
            ],
        },
    ],
    "overall_ranking": {
        "strategy": "weighted_average",
        "weights": {"duel": 0.5, "ffa4": 0.5},
    },
    "benchmark_policy": {
        "stochasticity": "high",
        "description": "1v1 全循环双边换座 + 4人混战轮座消除出生点偏差，可自由勾选全部 6 张官方定稿图与种子数",
        "modes": {
            "duel": {
                "enabled_by_default": True,
                "pairing": "round_robin_swap_seats",
                "maps": ["twinlakes", "yinyang", "stonecircle", "skybridge", "ruins", "icefloes"],
                "seeds": [101, 202],
                "swap_seats": True,
            },
            "ffa4": {
                "enabled_by_default": True,
                "pairing": "balanced_pods_seat_rotated",
                "maps": ["twinlakes", "yinyang", "stonecircle", "skybridge", "ruins", "icefloes"],
                "seeds": [101],
                "rotations": 4,
                "max_pods": 15,
            },
        },
    },
    "player_policy": {
        "max_anchors": 6,
        "description": "玩家最新提交自动对标管理员榜官模进行标准化评测（1v1 换座 + 4人混战轮座），并直接与官模对照线同榜排名",
        "modes": {
            "duel": {
                "enabled_by_default": True,
                "scenarios": ["twinlakes", "yinyang"],
                "seeds": [101],
                "swap_seats": True,
            },
            "ffa4": {
                "enabled_by_default": True,
                "scenarios": ["twinlakes", "yinyang"],
                "seeds": [101],
                "rotations": 2,
                "max_pods": 4,
            },
        },
    },
}

BOOMERANG_BRIEF_MD = """# 回旋镖大作战（Boomerang Brawl · dartfu-v3）

移植自 `chen-006/meow-ai-arena` 第 11 集完整整数物理规则。你提交一个**单文件 Python 3 程序**（≤ 64KB，仅限安全标准库），通过标准输入/输出实时控制一名体素角色。

## 1. 核心玩法
- 每人手持一把回旋镖，扔出后先减速飞至最远 7.2m（12步），悬停 3 步，随后加速追回主人当前位置（可通过走位“拉弧线”）。
- 命中对手（飞镖半径 `320` + 身体半径 `400` = `720mm` 扫掠判定）或近战挥砍（`1500mm`，左右 60°）直接淘汰目标；掉入坑中/塌陷区同样出局。
- **0.2 秒反应延迟（DELAY=4 步）**：你看到的自己和自己的镖是实时的，其他所有角色和镖都是 4 步前的快照！
- **草丛隐身**：对手站在草丛且未暴露（`expose=0`）、镖未飞行、距离 > 2.5m 时不可见（`vis=0`）。
- **高级博弈机制**：
  - **挥砍格挡**：持镖近战（`ACT=2`）可把正前方 ±20°、1.5m 内敌方飞行的镖直接打落在地。
  - **空手踢击**：无镖近战（`ACT=2`）把敌人踢飞滑行 12 步（约 2.8m），途中不掉坑，只在硬直末步看落点是否在坑上！
  - **三段冲刺与冲刺斩**：`ACT=3`（前摇2步 + 移动4步每步750mm越坑 + 收势2步，CD 20步）；冲刺移动中给 `ACT=2` 可立即衔接近战！
  - **穿墙召回**：镖落地后站定给 `ACT=4` 引导 12 步，镖起飞并穿墙追回主人。
  - **镖撞镖**：两把飞行中的镖相距 ≤ 640mm 时双双落地。
- **地形塌陷**：第 240 步（12 秒）开始每 30 步按 `WAVE` 图塌陷一波，迫使决战向安全区聚拢。

## 2. 文本通信协议（stdin / stdout）
- 长度单位：毫米（`1000 = 1m`，每格 `CELL = 500mm`）；时间：20 步/秒，最多 800 步。
- **开局头信息**（读一次）：
  ```
  DART 2
  CFG MODE=0 STEPS=800 DELAY=4 ...
  SEAT <my_seat> <n_players> <step_ms> <first_ms>
  TEAMS <t0> <t1> ...
  MAP <W> <H> 500
  <H 行数字: 0=地面 1=墙 2=坑 3=草丛>
  WAVE
  <H 行字符: 0-9/a-z=塌陷波次, .=永不塌>
  SPAWN <x0> <y0> ...
  ```
- **每步观测**：
  ```
  <t>
  <n_players 行角色>: alive vis x y vx vy face st timer ax ay cd expose kills msg
  <n_players 行飞镖>: st x y vx vy left age
  ```
  角色 `st`: `0=free 1=throw 2=thrown 3=slash 4=slashed 5=kick 6=kicked 7=dash 8=stun 9=recall 10=dead`
  飞镖 `st`: `0=hand 1=out 2=back 3=ground 4=rise 5=gone 6=call`
- **每步回复**（一行 6 个整数并 `flush=True`）：
  ```
  MX MY ACT AX AY MSG
  ```
  - `MX MY`：移动方向向量（模长 ≥ 1000 为全速，0 0 为停下）
  - `ACT`：`0=无动作, 1=扔镖, 2=近战(有镖挥砍/空手踢), 3=冲刺, 4=召回`
  - `AX AY`：动作方向向量
  - `MSG`：0..65535（仅队友实时可见）

## 3. 计分规则
- **1v1 决斗**：胜 1 分 / 平 0.5 分 / 负 0 分。
- **4人混战**：按出局顺序名次分（3 / 2 / 1 / 0，并列平分）+ 每击杀 1 人 +1 分。
"""

BOOMERANG_STARTER_BOT = '''import math
import sys


def read_nonempty():
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip()
        if line:
            return line


def main():
    header = read_nonempty()
    if not header:
        return
    cfg_line = read_nonempty()
    cfg = {}
    for tok in cfg_line.split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            cfg[k] = int(v)

    seat_parts = read_nonempty().split()
    my_seat = int(seat_parts[1])
    n_players = int(seat_parts[2])
    teams = [int(x) for x in read_nonempty().split()[1:]]

    map_parts = read_nonempty().split()
    W, H, CELL = int(map_parts[1]), int(map_parts[2]), int(map_parts[3])
    grid = [[int(ch) for ch in read_nonempty()] for _ in range(H)]
    _wave_hdr = read_nonempty()
    waves = []
    for _ in range(H):
        row = []
        for ch in read_nonempty():
            if "0" <= ch <= "9":
                row.append(ord(ch) - ord("0"))
            elif "a" <= ch <= "z":
                row.append(10 + ord(ch) - ord("a"))
            else:
                row.append(-1)
        waves.append(row)
    _spawn = read_nonempty()

    col_start = cfg.get("COL_START", 240)
    col_every = cfg.get("COL_EVERY", 30)

    def safe_cell(gx, gy, t):
        if gx < 0 or gy < 0 or gx >= W or gy >= H:
            return False
        if grid[gy][gx] in (1, 2):
            return False
        w = waves[gy][gx]
        if w >= 0 and t + 25 >= col_start + w * col_every:
            return False
        return True

    # Find permanent safe anchor near center
    cx, cy = (W * CELL) // 2, (H * CELL) // 2
    best_safe = (cx, cy)
    best_d = 10**18
    for gy in range(H):
        for gx in range(W):
            if grid[gy][gx] in (0, 3) and waves[gy][gx] < 0:
                px, py = gx * CELL + CELL // 2, gy * CELL + CELL // 2
                d = (px - cx) ** 2 + (py - cy) ** 2
                if d < best_d:
                    best_d = d
                    best_safe = (px, py)

    while True:
        t_line = read_nonempty()
        if t_line is None:
            break
        t = int(t_line)
        players = [[int(v) for v in read_nonempty().split()] for _ in range(n_players)]
        darts = [[int(v) for v in read_nonempty().split()] for _ in range(n_players)]

        me = players[my_seat]
        my_dart = darts[my_seat]
        mx, my, act, ax, ay = 0, 0, 0, 0, 0

        if me[0] == 1:  # alive
            x, y, st, cd = me[2], me[3], me[7], me[11]
            # Find nearest visible enemy
            enemy = None
            enemy_d = 10**18
            for k in range(n_players):
                if k == my_seat or teams[k] == teams[my_seat]:
                    continue
                p = players[k]
                if p[0] == 1 and p[1] == 1:
                    d = math.hypot(p[2] - x, p[3] - y)
                    if d < enemy_d:
                        enemy_d = d
                        enemy = p

            # Move toward safe zone if current tile is collapsing soon
            gx, gy = x // CELL, y // CELL
            if not safe_cell(gx, gy, t):
                mx, my = best_safe[0] - x, best_safe[1] - y
            elif my_dart[0] == 3:
                # Pick up grounded dart
                mx, my = my_dart[1] - x, my_dart[2] - y
                if math.hypot(mx, my) > 3600 and st == 0:
                    mx, my, act = 0, 0, 4  # recall
            elif enemy is not None:
                dx, dy = enemy[2] - x, enemy[3] - y
                if enemy_d < 1450 and st == 0:
                    act, ax, ay = 2, dx, dy  # melee slash or kick
                elif my_dart[0] == 0 and enemy_d < 6800 and st == 0:
                    # Lead target slightly for 4-tick delay
                    lead_x = enemy[2] + enemy[4] * 6 - x
                    lead_y = enemy[3] + enemy[5] * 6 - y
                    act, ax, ay = 1, int(lead_x), int(lead_y)
                else:
                    # Strafe around enemy while staying safe
                    tx = -dy if (t // 20) % 2 == 0 else dy
                    ty = dx if (t // 20) % 2 == 0 else -dx
                    mx = int(tx * 0.7 + (best_safe[0] - x) * 0.3)
                    my = int(ty * 0.7 + (best_safe[1] - y) * 0.3)
            else:
                mx, my = best_safe[0] - x, best_safe[1] - y

            # Clamp movement step safety check
            norm = math.hypot(mx, my)
            if norm > 0:
                nx = int(x + mx / norm * 450)
                ny = int(y + my / norm * 450)
                if not safe_cell(nx // CELL, ny // CELL, t):
                    mx, my = best_safe[0] - x, best_safe[1] - y
                mx = int(mx * 1000 / max(1.0, math.hypot(mx, my)))
                my = int(my * 1000 / max(1.0, math.hypot(mx, my)))

        print(f"{mx} {my} {act} {ax} {ay} 0", flush=True)


if __name__ == "__main__":
    main()
'''


def _make_personality_bot(
    aggression: float,
    dodge_weight: float,
    dash_freq: int,
    lead_ticks: int,
    prefer_block: bool,
) -> str:
    """Generate distinct competitive Python bots with grid BFS pathfinding & pit-safe navigation."""
    return f'''import collections
import math
import sys

AGGRESSION = {aggression}
DODGE_WEIGHT = {dodge_weight}
DASH_FREQ = {dash_freq}
LEAD_TICKS = {lead_ticks}
PREFER_BLOCK = {prefer_block!r}


def read_nonempty():
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip()
        if line:
            return line


def main():
    if not read_nonempty():
        return
    cfg = {{}}
    for tok in read_nonempty().split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            cfg[k] = int(v)
    sp = read_nonempty().split()
    my_seat, n_players = int(sp[1]), int(sp[2])
    teams = [int(x) for x in read_nonempty().split()[1:]]
    mp = read_nonempty().split()
    W, H, CELL = int(mp[1]), int(mp[2]), int(mp[3])
    grid = [[int(ch) for ch in read_nonempty()] for _ in range(H)]
    read_nonempty()
    waves = []
    for _ in range(H):
        row = []
        for ch in read_nonempty():
            if "0" <= ch <= "9":
                row.append(ord(ch) - ord("0"))
            elif "a" <= ch <= "z":
                row.append(10 + ord(ch) - ord("a"))
            else:
                row.append(-1)
        waves.append(row)
    read_nonempty()

    col_start = cfg.get("COL_START", 240)
    col_every = cfg.get("COL_EVERY", 30)
    cx, cy = (W * CELL) // 2, (H * CELL) // 2

    def cell_walkable(gx, gy, t, margin=30):
        if gx < 0 or gy < 0 or gx >= W or gy >= H:
            return False
        if grid[gy][gx] in (1, 2):
            return False
        w = waves[gy][gx]
        if w >= 0 and t + margin >= col_start + w * col_every:
            return False
        return True

    def cell_pit_clear(gx, gy, t, margin=25):
        if not cell_walkable(gx, gy, t, margin):
            return False
        # Prefer tiles not adjacent to pits when safe alternatives exist
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = gx + dx, gy + dy
            if nx < 0 or ny < 0 or nx >= W or ny >= H:
                return False
            if grid[ny][nx] == 2:
                return False
            w = waves[ny][nx]
            if w >= 0 and t + margin >= col_start + w * col_every:
                return False
        return True

    def point_safe(px, py, t, margin=25):
        for ox, oy in ((0, 0), (160, 0), (-160, 0), (0, 160), (0, -160)):
            if not cell_walkable((px + ox) // CELL, (py + oy) // CELL, t, margin):
                return False
        return True

    anchors = []
    for gy in range(H):
        for gx in range(W):
            if grid[gy][gx] in (0, 3) and waves[gy][gx] < 0 and cell_pit_clear(gx, gy, 0, 0):
                anchors.append((gx * CELL + CELL // 2, gy * CELL + CELL // 2))
    if not anchors:
        for gy in range(H):
            for gx in range(W):
                if grid[gy][gx] in (0, 3) and waves[gy][gx] < 0:
                    anchors.append((gx * CELL + CELL // 2, gy * CELL + CELL // 2))
    if not anchors:
        anchors = [(cx, cy)]
    anchor = min(anchors, key=lambda pt: (pt[0] - cx) ** 2 + (pt[1] - cy) ** 2)

    def bfs_next_dir(sx, sy, tx, ty, t):
        sgx, sgy = max(0, min(W - 1, sx // CELL)), max(0, min(H - 1, sy // CELL))
        tgx, tgy = max(0, min(W - 1, tx // CELL)), max(0, min(H - 1, ty // CELL))
        if (sgx, sgy) == (tgx, tgy):
            return tx - sx, ty - sy
        q = collections.deque([(tgx, tgy)])
        dist = {{(tgx, tgy): 0}}
        while q:
            gx, gy = q.popleft()
            d = dist[(gx, gy)]
            if d > 40:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = gx + dx, gy + dy
                if (nx, ny) not in dist and cell_walkable(nx, ny, t, 20):
                    dist[(nx, ny)] = d + 1
                    q.append((nx, ny))
        best = None
        best_score = 10**9
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nx, ny = sgx + dx, sgy + dy
            if not cell_walkable(nx, ny, t, 20):
                continue
            if dx != 0 and dy != 0:
                if not (cell_walkable(sgx + dx, sgy, t, 20) and cell_walkable(sgx, sgy + dy, t, 20)):
                    continue
            if (nx, ny) in dist:
                sc = dist[(nx, ny)] * 10 + (0 if cell_pit_clear(nx, ny, t, 20) else 4)
                if sc < best_score:
                    best_score = sc
                    best = (nx * CELL + CELL // 2 - sx, ny * CELL + CELL // 2 - sy)
        return best if best else (anchor[0] - sx, anchor[1] - sy)

    def line_clear(x0, y0, x1, y1, t):
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(2, int(dist // 250))
        for i in range(1, steps):
            rx = int(x0 + (x1 - x0) * i / steps)
            ry = int(y0 + (y1 - y0) * i / steps)
            gx, gy = rx // CELL, ry // CELL
            if 0 <= gx < W and 0 <= gy < H and grid[gy][gx] == 1:
                w = waves[gy][gx]
                if w < 0 or t < col_start + w * col_every:
                    return False
        return True

    while True:
        tl = read_nonempty()
        if tl is None:
            break
        t = int(tl)
        players = [[int(v) for v in read_nonempty().split()] for _ in range(n_players)]
        darts = [[int(v) for v in read_nonempty().split()] for _ in range(n_players)]
        me = players[my_seat]
        my_dart = darts[my_seat]
        mx, my, act, ax, ay = 0, 0, 0, 0, 0

        if me[0] == 1:
            x, y, st, cd = me[2], me[3], me[7], me[11]
            # 1. Incoming enemy dart threat
            threat = None
            threat_d = 10**18
            for k in range(n_players):
                if k == my_seat:
                    continue
                d = darts[k]
                if d[0] in (1, 2, 6):
                    dist = math.hypot(d[1] - x, d[2] - y)
                    if dist < 3400 and dist < threat_d:
                        threat_d = dist
                        threat = d

            # 2. Nearest visible enemy
            enemy = None
            enemy_d = 10**18
            for k in range(n_players):
                if k == my_seat or teams[k] == teams[my_seat]:
                    continue
                p = players[k]
                if p[0] == 1 and p[1] == 1:
                    dist = math.hypot(p[2] - x, p[3] - y)
                    if dist < enemy_d:
                        enemy_d = dist
                        enemy = p

            # Defensive block or sidestep
            if threat is not None:
                tdx, tdy = threat[1] - x, threat[2] - y
                if PREFER_BLOCK and my_dart[0] == 0 and st == 0 and 720 <= threat_d <= 1520:
                    act, ax, ay = 2, tdx, tdy
                else:
                    vx, vy = threat[3], threat[4]
                    if vx == 0 and vy == 0:
                        vx, vy = -tdx, -tdy
                    c1x, c1y = -vy, vx
                    c2x, c2y = vy, -vx
                    n1 = max(1.0, math.hypot(c1x, c1y))
                    tx1, ty1 = int(x + c1x / n1 * 500), int(y + c1y / n1 * 500)
                    tx2, ty2 = int(x + c2x / n1 * 500), int(y + c2y / n1 * 500)
                    if point_safe(tx1, ty1, t, 20):
                        mx, my = int(c1x * DODGE_WEIGHT), int(c1y * DODGE_WEIGHT)
                    elif point_safe(tx2, ty2, t, 20):
                        mx, my = int(c2x * DODGE_WEIGHT), int(c2y * DODGE_WEIGHT)

            # Offense & pathfinding
            if act == 0:
                if not point_safe(x, y, t, 40):
                    mx, my = bfs_next_dir(x, y, anchor[0], anchor[1], t)
                elif my_dart[0] == 3:
                    dd = math.hypot(my_dart[1] - x, my_dart[2] - y)
                    if dd > 3000 and st == 0 and (threat is None or threat_d > 2600):
                        mx, my, act = 0, 0, 4
                    else:
                        mx, my = bfs_next_dir(x, y, my_dart[1], my_dart[2], t)
                elif enemy is not None:
                    dx, dy = enemy[2] - x, enemy[3] - y
                    if enemy_d <= 1480 and st == 0 and line_clear(x, y, enemy[2], enemy[3], t):
                        act, ax, ay = 2, dx, dy
                    elif my_dart[0] == 0 and enemy_d <= 6900 and st == 0 and line_clear(x, y, enemy[2], enemy[3], t):
                        lx = int(enemy[2] + enemy[4] * LEAD_TICKS - x)
                        ly = int(enemy[3] + enemy[5] * LEAD_TICKS - y)
                        act, ax, ay = 1, lx, ly
                    elif cd == 0 and st == 0 and DASH_FREQ > 0 and (t + my_seat * 7) % DASH_FREQ == 0 and 2200 < enemy_d < 4600:
                        dn = max(1.0, enemy_d)
                        lx, ly = int(x + dx / dn * 3000), int(y + dy / dn * 3000)
                        if point_safe(lx, ly, t, 25):
                            act, ax, ay = 3, dx, dy
                    if not mx and not my:
                        if enemy_d > 4800 or not line_clear(x, y, enemy[2], enemy[3], t):
                            mx, my = bfs_next_dir(x, y, enemy[2], enemy[3], t)
                        else:
                            sdir = 1 if ((t // 22 + my_seat) % 2 == 0) else -1
                            sx, sy = -dy * sdir, dx * sdir
                            mx = int(dx * AGGRESSION + sx * 0.75 + (anchor[0] - x) * 0.25)
                            my = int(dy * AGGRESSION + sy * 0.75 + (anchor[1] - y) * 0.25)
                else:
                    mx, my = bfs_next_dir(x, y, anchor[0], anchor[1], t)

            # Strict step-by-step pit safety filter (check both 260mm and 520mm ahead!)
            if mx or my:
                base_ang = math.atan2(my, mx)
                chosen = None
                for off in (0.0, 0.4, -0.4, 0.85, -0.85, 1.35, -1.35, 1.9, -1.9, 2.5, -2.5, 3.14):
                    ang = base_ang + off
                    ca, sa = math.cos(ang), math.sin(ang)
                    if point_safe(int(x + ca * 260), int(y + sa * 260), t, 18) and point_safe(int(x + ca * 520), int(y + sa * 520), t, 18):
                        chosen = (int(ca * 1000), int(sa * 1000))
                        break
                if chosen:
                    mx, my = chosen
                else:
                    mx, my = 0, 0

        print(f"{{mx}} {{my}} {{act}} {{ax}} {{ay}} 0", flush=True)


if __name__ == "__main__":
    main()
'''


BOOMERANG_SMOKE_BOTS = {
    "vanguard_hunter": _make_personality_bot(aggression=0.85, dodge_weight=1.0, dash_freq=28, lead_ticks=6, prefer_block=True),
    "phantom_dodger": _make_personality_bot(aggression=0.25, dodge_weight=1.5, dash_freq=35, lead_ticks=5, prefer_block=True),
    "storm_rusher": _make_personality_bot(aggression=1.15, dodge_weight=0.7, dash_freq=20, lead_ticks=4, prefer_block=False),
    "zen_tactician": _make_personality_bot(aggression=0.45, dodge_weight=1.2, dash_freq=40, lead_ticks=7, prefer_block=True),
}
