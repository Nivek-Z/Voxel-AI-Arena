import json
import math

MATERIALS = {
    "road": dict(name="路面", max_len=2.5, kg_m=50, EA=3e8, tension=90e3, comp=90e3, buckle=300e3, cost_m=150, cost_each=0),
    "wood": dict(name="木杆", max_len=3.0, kg_m=12, EA=6e7, tension=50e3, comp=50e3, buckle=120e3, cost_m=40, cost_each=0),
    "steel": dict(name="钢杆", max_len=6.0, kg_m=35, EA=4e8, tension=140e3, comp=140e3, buckle=900e3, cost_m=160, cost_each=0),
    "cable": dict(name="钢索", max_len=30.0, kg_m=4, EA=2e8, tension=90e3, comp=0, buckle=0, cost_m=70, cost_each=0),
    "spring": dict(name="弹簧", max_len=4.0, kg_m=10, k=4e5, tension=60e3, comp=60e3, buckle=1e12, cost_m=30, cost_each=300),
    "hydraulic": dict(name="液压杆", max_len=5.0, kg_m=40, EA=3e8, tension=250e3, comp=250e3, buckle=1e12, cost_m=150, cost_each=800,
                      speed=15.0, ratio=(0.5, 2.0)),
}
MAT_ORDER = ["road", "wood", "steel", "cable", "spring", "hydraulic"]
MAT_COLORS = {
    0: "#3B4252",  # road: slate asphalt
    1: "#D99B3C",  # wood: honey yellow
    2: "#C94A38",  # steel: vermilion
    3: "#4B5563",  # cable: dark grey
    4: "#84CC16",  # spring: lime
    5: "#06B6D4",  # hydraulic: cyan
}
MAT_RADII = {
    0: 0.14,  # road
    1: 0.085, # wood
    2: 0.10,  # steel
    3: 0.045, # cable
    4: 0.075, # spring
    5: 0.11,  # hydraulic
}

JOINT_KG = 5.0
JOINT_COST = 20
SENSOR_COST = {"plate": 100, "gate": 100, "start": 0, "horn": 50}
LIGHT_COST = 200
LIMITS = dict(nodes=300, members=600, sensors=20, rules=40, lights=4, min_len=0.3, min_gap=0.1)

VEHICLES = {
    "car":   dict(name="小轿车", mass=1000, wb=1.1, r=0.22, h=0.42, br=0.14, speed=8.0, accel=3.0, brake=6.0),
    "van":   dict(name="面包车", mass=1800, wb=1.2, r=0.22, h=0.55, br=0.15, speed=7.0, accel=2.5, brake=5.0),
    "truck": dict(name="卡车",   mass=5000, wb=1.9, r=0.28, h=0.65, br=0.18, speed=5.5, accel=1.8, brake=4.0),
}
SAB = dict(
    mass=2500, length=3.0, height=1.5, budget=6000, wheels=(2, 4), wheel_r=0.22, wheel_kg=80, body_r=0.1,
    speed=10.0, accel=4.0, brake=6.0, nodes=40, members=120, sensors=10, rules=30, ballast_cost=1.0,
    hyd_speed=3.0, hyd_accel=5.0,
)
GROUP_OFFSET = 100

FAIL_REASONS = {0: "", 1: "落水/坠落", 2: "翻车/车身触地", 3: "摔坏", 4: "超时未到", 5: "撞船", 6: "散架", 7: "异常"}
ANOMALY = {0: "", 1: "速度超限", 2: "穿模", 3: "数值错误", 4: "杆件异常拉伸"}
SIM = dict(dt=1.0 / 60.0, substeps=20, gravity=9.81, damping=0.15, vcap=60.0, landing=12.0, rec_every=2, settle=2.5)

REF_COSTS = {
    "1": 3509.84,
    "2": 10616.73,
    "3": 7967.26,
    "4": 12342.52,
    "5": 8216.12,
    "6": 16709.27,
}


class DesignError(Exception):
    pass


def _no_const(c):
    raise ValueError(f"JSON 不能含非有限数值 {c}")


def _loads_strict(text):
    if not isinstance(text, str):
        raise DesignError("文件必须是 UTF-8 文本")
    s = text.lstrip("\ufeff")
    try:
        return json.loads(s, parse_constant=_no_const)
    except Exception as e:
        raise DesignError(f"JSON 解析失败: {e}")


def _num(v, where, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise DesignError(f"{where} 必须是数字")
    try:
        fv = float(v)
    except OverflowError:
        raise DesignError(f"{where} 数值溢出")
    if not math.isfinite(fv):
        raise DesignError(f"{where} 必须是有限数字")
    if lo is not None and fv < lo:
        raise DesignError(f"{where}={fv:g} < {lo:g}")
    if hi is not None and fv > hi:
        raise DesignError(f"{where}={fv:g} > {hi:g}")
    return fv


def _point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def _name_of(i, na):
    return f"A{i}" if i < na else f"nodes[{i - na}]"


def parse_design(lv, d):
    if not isinstance(d, dict):
        raise DesignError("设计顶层必须是 JSON 对象")
    for k in ("nodes", "members", "sensors", "lights", "rules"):
        if k in d and not isinstance(d[k], list):
            raise DesignError(f"{k} 必须是列表")
    for k in ("sensors", "lights", "rules"):
        for i, e in enumerate(d.get(k, [])):
            if not isinstance(e, dict):
                raise DesignError(f"{k}[{i}] 必须是 JSON 对象")
    errs = []
    anchors = [(float(a[0]), float(a[1])) for a in lv["anchors"]]
    nodes = [(x, y, True) for x, y in anchors]
    raw_nodes = d.get("nodes", [])
    if len(raw_nodes) > LIMITS["nodes"]:
        errs.append(f"节点超过上限 {LIMITS['nodes']}")
    ba = lv["build_area"]
    polys = lv.get("solid", [])
    for k, nd in enumerate(raw_nodes):
        try:
            if not isinstance(nd, list) or len(nd) != 2:
                raise DesignError(f"nodes[{k}] 应为 [x, y]")
            x = _num(nd[0], f"nodes[{k}][0]")
            y = _num(nd[1], f"nodes[{k}][1]")
        except DesignError as e:
            errs.append(str(e))
            nodes.append((0.0, 0.0, False))
            continue
        if not (ba["x"][0] <= x <= ba["x"][1] and ba["y"][0] <= y <= ba["y"][1]):
            errs.append(f"nodes[{k}] ({x},{y}) 超出可建造范围")
        for poly in polys:
            if _point_in_poly(x, y, poly):
                errs.append(f"nodes[{k}] ({x},{y}) 在地面/岩石内部")
        nodes.append((x, y, False))
    na = len(anchors)
    pts = sorted(range(len(nodes)), key=lambda idx: nodes[idx][0])
    for a in range(len(pts)):
        for b in range(a + 1, len(pts)):
            i, j = pts[a], pts[b]
            if nodes[j][0] - nodes[i][0] > LIMITS["min_gap"]:
                break
            if math.hypot(nodes[i][0] - nodes[j][0], nodes[i][1] - nodes[j][1]) < LIMITS["min_gap"]:
                errs.append(f"节点间距小于 {LIMITS['min_gap']}m ({_name_of(i, na)} & {_name_of(j, na)})")

    def ref(r, where):
        if isinstance(r, str) and len(r) >= 2 and (r[0] == "A" or r[0] == "a") and r[1:].isdigit():
            idx = int(r[1:])
            if idx >= na:
                raise DesignError(f"{where}: 锚点 {r} 不存在")
            return idx
        if isinstance(r, int) and not isinstance(r, bool) and 0 <= r < len(raw_nodes):
            return na + r
        raise DesignError(f"{where}: 节点引用 {r} 无效")

    members = []
    raw_m = d.get("members", [])
    if len(raw_m) > LIMITS["members"]:
        errs.append(f"杆件超过上限 {LIMITS['members']}")
    seen = set()
    used = [False] * len(nodes)
    cost_detail = {}
    total = 0.0
    for k, m in enumerate(raw_m):
        where = f"members[{k}]"
        try:
            if not isinstance(m, list) or len(m) < 3:
                raise DesignError(f"{where} 格式错误")
            i, j = ref(m[0], where), ref(m[1], where)
            mat = m[2]
            if not isinstance(mat, str) or mat not in MATERIALS:
                raise DesignError(f"{where}: 未知材料 {mat}")
            if mat in lv.get("banned", []):
                raise DesignError(f"{where}: 本关禁用 {mat}")
            group = None
            if mat == "hydraulic":
                if len(m) < 4 or not isinstance(m[3], str) or not m[3].strip():
                    raise DesignError(f"{where}: 液压杆缺少组名")
                group = m[3]
            if i == j:
                raise DesignError(f"{where}: 两端相同")
            key = (min(i, j), max(i, j))
            if key in seen:
                raise DesignError(f"{where}: 重复杆件")
            seen.add(key)
            L = math.hypot(nodes[i][0] - nodes[j][0], nodes[i][1] - nodes[j][1])
            M = MATERIALS[mat]
            if L > M["max_len"] + 1e-9:
                raise DesignError(f"{where}: 长度 {L:.3f} > {M['max_len']}")
            if L < LIMITS["min_len"]:
                raise DesignError(f"{where}: 长度 {L:.3f} < {LIMITS['min_len']}")
            if nodes[i][2] and nodes[j][2]:
                raise DesignError(f"{where}: 两端均为锚点")
            c = M["cost_m"] * L + M["cost_each"]
            total += c
            cost_detail[M["name"]] = cost_detail.get(M["name"], 0.0) + c
            used[i] = True
            used[j] = True
            members.append((i, j, mat, group, L))
        except DesignError as e:
            errs.append(str(e))
    for k in range(na, len(nodes)):
        if not used[k]:
            errs.append(f"nodes[{k - na}] 未连接杆件")
    nnew = len(nodes) - na
    total += JOINT_COST * nnew
    cost_detail["节点"] = JOINT_COST * nnew

    sensors, lights, rules = [], [], []
    sid = {}
    groups = sorted({m[3] for m in members if m[3]})
    gid = {g: i for i, g in enumerate(groups)}
    raw_s = d.get("sensors", [])
    if len(raw_s) > LIMITS["sensors"]:
        errs.append(f"传感器超过上限 {LIMITS['sensors']}")
    for k, s in enumerate(raw_s):
        where = f"sensors[{k}]"
        try:
            t = s.get("type")
            name = s.get("id")
            if not isinstance(name, str) or name in sid:
                raise DesignError(f"{where}: id 必须为不重复字符串")
            mm = _num(s.get("min_mass", 0), f"{where}.min_mass", 0)
            if t == "plate":
                mi = s.get("member")
                if isinstance(mi, bool) or not isinstance(mi, int) or not (0 <= mi < len(members)) or members[mi][2] != "road":
                    raise DesignError(f"{where}: plate.member 必须是路面杆件下标")
                sensors.append(dict(type=0, ci=mi, x=0.0, dir=0, minmass=mm))
            elif t == "gate":
                x = _num(s.get("x"), f"{where}.x")
                dr = {"right": 1, "left": -1, "both": 0}.get(s.get("dir", "both"))
                if dr is None:
                    raise DesignError(f"{where}: dir 无效")
                sensors.append(dict(type=1, ci=-1, x=x, dir=dr, minmass=mm))
            elif t == "start":
                sensors.append(dict(type=2, ci=-1, x=0.0, dir=0, minmass=0.0))
            elif t == "horn":
                if not lv.get("ship"):
                    raise DesignError(f"{where}: 本关无船")
                sensors.append(dict(type=3, ci=-1, x=0.0, dir=0, minmass=0.0))
            else:
                raise DesignError(f"{where}: 未知传感器类型")
            sid[name] = len(sensors) - 1
            c = SENSOR_COST[t]
            total += c
            cost_detail["传感器"] = cost_detail.get("传感器", 0.0) + c
        except (DesignError, KeyError, TypeError, ValueError) as e:
            errs.append(str(e))

    lid = {}
    raw_l = d.get("lights", [])
    if raw_l and not lv.get("lights_allowed", True):
        errs.append("本关禁用红绿灯")
    if len(raw_l) > LIMITS["lights"]:
        errs.append(f"红绿灯超过上限 {LIMITS['lights']}")
    for k, l in enumerate(raw_l):
        where = f"lights[{k}]"
        try:
            name = l["id"]
            if not isinstance(name, str) or name in lid:
                raise DesignError(f"{where}: id 重复或无效")
            dr = {"right": 1, "left": -1, "both": 0}[l.get("dir", "both")]
            st = {"green": 0, "red": 1}[l.get("init", "green")]
            lights.append(dict(x=_num(l["x"], f"{where}.x"), dir=dr, state=st))
            lid[name] = len(lights) - 1
            total += LIGHT_COST
            cost_detail["红绿灯"] = cost_detail.get("红绿灯", 0.0) + LIGHT_COST
        except (DesignError, KeyError, TypeError, ValueError) as e:
            errs.append(str(e))

    raw_r = d.get("rules", [])
    if len(raw_r) > LIMITS["rules"]:
        errs.append(f"规则超过上限 {LIMITS['rules']}")
    H = MATERIALS["hydraulic"]
    for k, r in enumerate(raw_r):
        where = f"rules[{k}]"
        try:
            if r.get("on") not in sid:
                raise DesignError(f"{where}: on 传感器不存在")
            delay = _num(r.get("delay", 0), f"{where}.delay", 0, 120)
            act = r.get("do")
            if act == "hyd":
                g = r.get("group")
                if g not in gid:
                    raise DesignError(f"{where}: 液压组 {g} 不存在")
                ratio = _num(r["ratio"], f"{where}.ratio", H["ratio"][0], H["ratio"][1])
                sp = _num(r.get("speed", H["speed"]), f"{where}.speed", 0.05, H["speed"])
                acc = _num(r["accel"], f"{where}.accel", 0.5, 8 * H["speed"]) if "accel" in r else 0.0
                rules.append(dict(sensor=sid[r["on"]], delay=delay, act=0, arg=gid[g], v1=ratio, v2=sp, v3=acc))
            elif act == "light":
                if r.get("light") not in lid:
                    raise DesignError(f"{where}: 红绿灯不存在")
                st = {"green": 0, "red": 1}[r["state"]]
                rules.append(dict(sensor=sid[r["on"]], delay=delay, act=1, arg=lid[r["light"]], v1=st, v2=0.0, v3=0.0))
            else:
                raise DesignError(f"{where}: do 只能是 hyd 或 light")
        except (DesignError, KeyError, TypeError, ValueError) as e:
            errs.append(str(e))

    if lv.get("static_only") and (groups or sensors or lights or rules):
        errs.append("本关只能造静态桥：不能用液压杆、传感器、红绿灯、规则")
    total = round(total, 2)
    if not math.isfinite(total):
        errs.append("造价非法")
    budget = lv["budget"]
    if total > budget + 1e-6:
        errs.append(f"造价 {total:.0f} 超过预算 {budget}")
    if errs:
        raise DesignError("; ".join(errs[:3]))
    return dict(
        raw=d, nodes=nodes, members=members, sensors=sensors, lights=lights, rules=rules,
        cost=total, cost_detail=cost_detail, groups=groups, n_anchor=na,
    )


def _idx(v, n, where):
    if isinstance(v, bool) or not isinstance(v, int) or not (0 <= v < n):
        raise DesignError(f"{where} 节点下标无效")
    return v


def parse_sab(lv, d):
    if not isinstance(d, dict):
        raise DesignError("捣蛋车顶层必须是 JSON 对象")
    for k in ("nodes", "members", "wheels", "sensors", "rules", "ballast"):
        if k in d and not isinstance(d[k], list):
            raise DesignError(f"{k} 必须是列表")
    if "motor" in d and not isinstance(d["motor"], dict):
        raise DesignError("motor 必须是对象")
    errs = []
    raw_nodes = d.get("nodes", [])
    if len(raw_nodes) > SAB["nodes"]:
        raise DesignError(f"捣蛋车节点超过 {SAB['nodes']}")
    nodes = []
    for k, nd in enumerate(raw_nodes):
        if not isinstance(nd, list) or len(nd) != 2:
            raise DesignError(f"nodes[{k}] 应为 [x, y]")
        nodes.append((_num(nd[0], f"nodes[{k}][0]"), _num(nd[1], f"nodes[{k}][1]")))
    if len(nodes) < 2:
        errs.append("节点至少 2 个")
    for a in range(len(nodes)):
        for b in range(a + 1, len(nodes)):
            if math.hypot(nodes[a][0] - nodes[b][0], nodes[a][1] - nodes[b][1]) < LIMITS["min_gap"]:
                errs.append(f"nodes[{a}] 与 nodes[{b}] 过近")
    wheels = [_idx(w, len(nodes), f"wheels[{k}]") for k, w in enumerate(d.get("wheels", []))]
    if not (SAB["wheels"][0] <= len(wheels) <= SAB["wheels"][1]) or len(set(wheels)) != len(wheels):
        errs.append("轮子数须为 2~4 个且不重复")
    if errs:
        raise DesignError("; ".join(errs[:3]))
    ws = set(wheels)
    for k, (x, y) in enumerate(nodes):
        lo = SAB["wheel_r"] if k in ws else SAB["body_r"]
        if y < lo - 1e-9:
            errs.append(f"nodes[{k}] y={y} < {lo}")
        if x > 1e-9:
            errs.append(f"nodes[{k}] x={x} > 0")
    xs = [p[0] for p in nodes]
    ys = [p[1] for p in nodes]
    if max(xs) - min(xs) > SAB["length"] + 1e-9:
        errs.append(f"车长超过 {SAB['length']}m")
    if max(ys) > SAB["height"] + 1e-9:
        errs.append(f"车高超过 {SAB['height']}m")
    mass = [SAB["wheel_kg"] if k in ws else JOINT_KG for k in range(len(nodes))]
    cost = 0.0
    cons = []
    seen = set()
    groups = []
    used = [False] * len(nodes)
    raw_m = d.get("members", [])
    if len(raw_m) > SAB["members"]:
        errs.append(f"捣蛋车杆件超过 {SAB['members']}")
    for k, m in enumerate(raw_m):
        where = f"members[{k}]"
        try:
            if not isinstance(m, list) or len(m) < 3:
                raise DesignError(f"{where} 格式错误")
            i = _idx(m[0], len(nodes), f"{where}[0]")
            j = _idx(m[1], len(nodes), f"{where}[1]")
            mat = m[2]
            if i == j:
                raise DesignError(f"{where} 两端相同")
            if not isinstance(mat, str) or mat not in MATERIALS or mat == "road":
                raise DesignError(f"{where} 材料无效")
            key = (min(i, j), max(i, j))
            if key in seen:
                raise DesignError(f"{where} 重复杆件")
            seen.add(key)
            L = math.hypot(nodes[i][0] - nodes[j][0], nodes[i][1] - nodes[j][1])
            M = MATERIALS[mat]
            if L > M["max_len"] + 1e-9 or L < LIMITS["min_len"]:
                raise DesignError(f"{where} 长度超限")
            g = None
            if mat == "hydraulic":
                if len(m) < 4 or not isinstance(m[3], str) or not m[3].strip():
                    raise DesignError(f"{where} 缺少液压组名")
                g = m[3]
                if g not in groups:
                    groups.append(g)
            mm = M["kg_m"] * L
            mass[i] += mm / 2.0
            mass[j] += mm / 2.0
            cost += M["cost_m"] * L + M["cost_each"]
            used[i] = True
            used[j] = True
            cons.append((i, j, MAT_ORDER.index(mat), mat, GROUP_OFFSET + groups.index(g) if g is not None else -1))
        except DesignError as e:
            errs.append(str(e))
    for k in range(len(nodes)):
        if not used[k]:
            errs.append(f"nodes[{k}] 未连杆件")
    cost += JOINT_COST * len(nodes)
    for k, bl in enumerate(d.get("ballast", [])):
        try:
            if not isinstance(bl, list) or len(bl) != 2:
                raise DesignError(f"ballast[{k}] 格式错误")
            ni = _idx(bl[0], len(nodes), f"ballast[{k}][0]")
            kg = _num(bl[1], f"ballast[{k}][1]")
            if kg <= 0:
                raise DesignError(f"ballast[{k}] 质量须 > 0")
            mass[ni] += kg
            cost += SAB["ballast_cost"] * kg
        except DesignError as e:
            errs.append(str(e))
    total = sum(mass)
    if not math.isfinite(total) or total > SAB["mass"] + 1e-6:
        errs.append(f"总质量 {total:.0f}kg > {SAB['mass']}")
    if not math.isfinite(cost) or cost > SAB["budget"] + 1e-6:
        errs.append(f"造价 {cost:.0f} > {SAB['budget']}")
    mot = d.get("motor", {})
    speed = _num(mot.get("speed", 8), "motor.speed", 0.5, SAB["speed"])
    accel = _num(mot.get("accel", 3), "motor.accel", 0.1, SAB["accel"])
    sensors, rules, sid = [], [], {}
    raw_s = d.get("sensors", [])
    if len(raw_s) > SAB["sensors"]:
        errs.append(f"传感器超过 {SAB['sensors']}")
    for k, s in enumerate(raw_s[:SAB["sensors"]]):
        if not isinstance(s, dict):
            raise DesignError(f"sensors[{k}] 必须是对象")
        name = s.get("id")
        if not isinstance(name, str) or name in sid:
            errs.append(f"sensors[{k}] id 无效")
            continue
        t = s.get("type")
        if t == "start":
            sensors.append(dict(type=2, ci=-1, x=0.0, dir=0, minmass=0.0, veh=0))
        elif t == "mygate":
            sensors.append(dict(type=4, ci=-1, x=_num(s.get("x"), f"sensors[{k}].x"), dir=0, minmass=0.0, veh=0))
        else:
            errs.append(f"sensors[{k}] 类型无效")
            continue
        sid[name] = len(sensors) - 1
    H = MATERIALS["hydraulic"]
    raw_r = d.get("rules", [])
    if len(raw_r) > SAB["rules"]:
        errs.append(f"规则超过 {SAB['rules']}")
    for k, r in enumerate(raw_r[:SAB["rules"]]):
        try:
            if not isinstance(r, dict):
                raise DesignError(f"rules[{k}] 必须是对象")
            if r.get("on") not in sid or r.get("do") != "hyd" or r.get("group") not in groups:
                raise DesignError(f"rules[{k}] 引用无效")
            ratio = _num(r.get("ratio"), f"rules[{k}].ratio", H["ratio"][0], H["ratio"][1])
            dl = _num(r.get("delay", 0), f"rules[{k}].delay", 0, 120)
            sp = _num(r.get("speed", SAB["hyd_speed"]), f"rules[{k}].speed", 0.05, SAB["hyd_speed"])
            acc = _num(r["accel"], f"rules[{k}].accel", 0.5, SAB["hyd_accel"]) if "accel" in r else min(8 * sp, SAB["hyd_accel"])
            rules.append(dict(sensor=sid[r["on"]], delay=dl, act=0, arg=GROUP_OFFSET + groups.index(r["group"]), v1=ratio, v2=sp, v3=acc))
        except DesignError as e:
            errs.append(str(e))
    if errs:
        raise DesignError("; ".join(errs[:3]))
    return dict(
        raw=d, group_ids={g: GROUP_OFFSET + i for i, g in enumerate(groups)}, nodes=nodes, wheels=ws,
        mass_list=mass, mass=total, cost=round(cost, 2), cons=cons, speed=speed, accel=accel,
        sensors=sensors, rules=rules,
    )


def standard_vehicle(vt, dir_, spawn_x, ground_y, mass=None):
    V = VEHICLES[vt]
    m = mass or V["mass"]
    r, wb, h = V["r"], V["wb"], V["h"]
    rear_x = spawn_x - dir_ * wb
    wy = ground_y + r
    parts = [
        (rear_x, wy, 0.35 * m, r, 1),
        (spawn_x, wy, 0.35 * m, r, 1),
        (rear_x + dir_ * 0.1, wy + h, 0.15 * m, V["br"], 2),
        (spawn_x - dir_ * 0.1, wy + h, 0.15 * m, V["br"], 2),
    ]
    cons = [(0, 1), (2, 3), (0, 2), (1, 3), (0, 3), (1, 2)]
    return dict(
        type=vt, parts=parts, cons=[(a, b, 6, None) for a, b in cons], mass=m, dir=dir_,
        speed=V["speed"], accel=V["accel"], brake=V["brake"], sab=0,
    )


def sab_vehicle(lv, S, depart):
    sx = lv["spawn"]["left"]
    gy = lv.get("ground_y", 0.0)
    parts = []
    for k, (x, y) in enumerate(S["nodes"]):
        if k in S["wheels"]:
            parts.append((sx + x, gy + y, S["mass_list"][k], SAB["wheel_r"], 1))
        else:
            parts.append((sx + x, gy + y, S["mass_list"][k], SAB["body_r"], 2))
    return dict(
        type="saboteur", parts=parts, cons=S["cons"], mass=S["mass"], dir=1, speed=S["speed"], accel=S["accel"],
        brake=SAB["brake"], sab=1, depart=depart, sensors=S["sensors"], rules=S["rules"],
    )


def build_sim(lv, P, scenario, sab=None, rec_every=2):
    s = SIM
    lines = []
    W = lines.append
    tmax = scenario.get("tmax", lv["tmax"])
    W("BRIDGESIM 1")
    W(f"params {s['dt']!r} {s['substeps']} {tmax} {s['gravity']} {s['damping']} {s['vcap']} {s['landing']} {rec_every} {s['settle']}")
    W(f"world {lv.get('water_y', -1e9)} {lv['kill_y']} {lv['finish']['left']} {lv['finish']['right']}")
    segs = []
    for pl in lv["terrain"]:
        for a, b in zip(pl, pl[1:]):
            segs.append((a[0], a[1], b[0], b[1]))
    W(f"T {len(segs)}")
    for sg in segs:
        W(f"{sg[0]!r} {sg[1]!r} {sg[2]!r} {sg[3]!r}")
    parts = []
    mass = [JOINT_KG] * len(P["nodes"])
    for (i, j, mat, g, L) in P["members"]:
        mm = MATERIALS[mat]["kg_m"] * L
        mass[i] += mm / 2.0
        mass[j] += mm / 2.0
    for k, (x, y, fixed) in enumerate(P["nodes"]):
        parts.append((x, y, 0.0 if fixed else mass[k], 0.0, 0, -1))
    cons = []
    gid = {g: i for i, g in enumerate(P["groups"])}
    for (i, j, mat, g, L) in P["members"]:
        M = MATERIALS[mat]
        kind = MAT_ORDER.index(mat)
        k_val = M["k"] if mat == "spring" else M["EA"] / L
        cons.append((i, j, kind, L, k_val, M["tension"], M["comp"] if mat != "cable" else 0, M["buckle"], -1,
                     gid.get(g, -1), M.get("speed", 0)))
    vehs = []
    vlist = []
    for v in scenario["vehicles"]:
        dir_ = 1 if v["from"] == "left" else -1
        sx = lv["spawn"]["left"] if dir_ > 0 else lv["spawn"]["right"]
        vd = standard_vehicle(v["type"], dir_, sx, lv.get("ground_y", 0.0), v.get("mass"))
        vd["depart"] = float(v["t"])
        vlist.append(vd)
    if sab is not None:
        vlist.insert(0, sab)
    for vi, v in enumerate(vlist):
        p0 = len(parts)
        c0 = len(cons)
        v["p0"] = p0
        v["c0"] = c0
        for (x, y, m, r, kind) in v["parts"]:
            parts.append((x, y, m, r, kind, vi))
        for c in v["cons"]:
            a, b, kind = c[0], c[1], c[2]
            xa, ya = v["parts"][a][:2]
            xb, yb = v["parts"][b][:2]
            L = math.hypot(xa - xb, ya - yb)
            if kind == 6:
                cons.append((p0 + a, p0 + b, 6, L, 0, 1e12, 1e12, 1e18, vi, -1, 0))
            else:
                mat = c[3]
                M = MATERIALS[mat]
                k_val = M["k"] if mat == "spring" else M["EA"] / L
                cons.append((p0 + a, p0 + b, kind, L, k_val, M["tension"], M["comp"] if mat != "cable" else 0, M["buckle"], vi,
                             c[4] if len(c) > 4 else -1, M.get("speed", 0)))
        vehs.append((v["depart"], v["dir"], v["speed"], v["accel"], v["brake"], v["mass"], p0, len(v["parts"]), c0, len(cons) - c0, v["sab"]))
    W(f"P {len(parts)}")
    for p in parts:
        W(f"{p[0]!r} {p[1]!r} {p[2]!r} {p[3]!r} {p[4]} {p[5]}")
    W(f"C {len(cons)}")
    for c in cons:
        W(f"{c[0]} {c[1]} {c[2]} {c[3]!r} {c[4]!r} {c[5]!r} {c[6]!r} {c[7]!r} {c[8]} {c[9]} {c[10]!r}")
    W(f"V {len(vehs)}")
    for v in vehs:
        W(f"{v[0]!r} {v[1]} {v[2]!r} {v[3]!r} {v[4]!r} {v[5]!r} {v[6]} {v[7]} {v[8]} {v[9]} {v[10]}")
    W(f"L {len(P['lights'])}")
    for l in P["lights"]:
        W(f"{l['x']!r} {l['dir']} {l['state']}")
    sens = list(P["sensors"]) + (sab.get("sensors", []) if sab else [])
    rules = list(P["rules"])
    if sab:
        off = len(P["sensors"])
        for r in sab.get("rules", []):
            rr = dict(r)
            rr["sensor"] = r["sensor"] + off
            rules.append(rr)
    W(f"S {len(sens)}")
    for se in sens:
        W(f"{se['type']} {se['ci']} {se['x']!r} {se['dir']} {se['minmass']!r} {se.get('veh', -1)}")
    W(f"R {len(rules)}")
    for r in rules:
        W(f"{r['sensor']} {r['delay']!r} {r['act']} {r['arg']} {r['v1']!r} {r['v2']!r} {float(r.get('v3', 0))!r}")
    ship = lv.get("ship")
    if ship and scenario.get("ship"):
        W(f"SHIP 1 {float(scenario['ship']['t'])!r} {ship['dur']} {ship['x'][0]} {ship['x'][1]} {ship['y'][0]} {ship['y'][1]} {ship['lead']}")
    else:
        W("SHIP 0 0 0 0 0 0 0 0")
    return "\n".join(lines) + "\n", parts, cons, vlist


def parse_sim_out(out):
    res = dict(ok=False, anomaly=0, shiphit=False, t_end=0.0, vehicles=[], broken=0, peak=[], events=[])
    for line in (out or "").splitlines():
        t = line.split()
        if not t:
            continue
        k = t[0]
        if k == "RESULT" and len(t) >= 5:
            res["ok"] = (int(t[1]) == 1)
            res["anomaly"] = int(t[2])
            res["shiphit"] = (int(t[3]) == 1)
            res["t_end"] = float(t[4])
        elif k == "VEH" and len(t) >= 5:
            res["vehicles"].append(dict(idx=int(t[1]), status=int(t[2]), reason=int(t[3]), t=float(t[4])))
        elif k == "BROKEN" and len(t) >= 2:
            res["broken"] = int(t[1])
        elif k == "PEAK":
            res["peak"] = [float(x) for x in t[1:]]
        elif k == "EV":
            res["events"].append(line[3:])
    return res


def parse_raw_frames(text, nparts, ncons):
    frames = []
    lines = (text or "").splitlines()
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        if ln.startswith("F "):
            if i + 3 >= n:
                break
            try:
                t = float(ln[2:])
                pos = [float(x) for x in lines[i + 1].split()]
                st = [int(x) for x in lines[i + 2].split()]
                vl = lines[i + 3].split("|")
                vs = [int(x) for x in vl[0].split()]
                ls = [int(x) for x in vl[1].split()] if len(vl) > 1 else []
            except Exception:
                break
            if len(pos) == 2 * nparts and len(st) == ncons:
                frames.append((t, pos, st, vs, ls))
            i += 4
        elif ln.startswith("RESULT "):
            break
        else:
            i += 1
    return frames


def extract_bundle(raw_action):
    if not raw_action:
        return {}
    if isinstance(raw_action, dict):
        obj = raw_action
    elif isinstance(raw_action, str):
        try:
            obj = json.loads(raw_action)
        except Exception:
            return {}
    else:
        return {}
    if not isinstance(obj, dict):
        return {}
    if isinstance(obj.get("files"), dict):
        return obj["files"]
    return obj


def level_view(lv):
    keys = [
        "id", "name", "budget", "terrain", "solid", "water_y", "kill_y",
        "anchors", "build_area", "finish", "spawn", "ship", "view",
        "static_only", "sab_deadline",
    ]
    return {k: lv[k] for k in keys if k in lv}


def summarize_bridge_result(res, scenario, has_sab=False):
    lines = []
    vs = res.get("vehicles") or []
    names = []
    if has_sab:
        names.append("捣蛋车")
    for v in scenario.get("vehicles", []):
        vname = VEHICLES.get(v["type"], {}).get("name", v["type"])
        dir_txt = "左→右" if v["from"] == "left" else "右→左"
        names.append(f"{vname}（{dir_txt}，{v['t']}秒出发）")
    for n, v in zip(names, vs):
        if v["status"] == 2:
            lines.append(f"  {n}：到达（{v['t']:.1f} 秒）")
        else:
            why = FAIL_REASONS.get(v["reason"], "?") if v["status"] == 3 else "未出发/未完成"
            lines.append(f"  {n}：失败 —— {why}（{v['t']:.1f} 秒）")
    if res.get("anomaly"):
        lines.append(f"  物理异常：{ANOMALY.get(res['anomaly'])} —— 判失败")
    if res.get("shiphit"):
        lines.append("  船撞上了桥 —— 判失败")
    lines.append(f"  断裂杆件：{res.get('broken', 0)} 根")
    return {"ok": bool(res.get("ok")), "text": "\n".join(lines)}


def format_sidebar_events(raw_events, scenario, has_sab=False, header_note=None):
    out = []
    if header_note:
        out.append({"t": 0, "text": header_note})
    vnames = (["捣蛋车"] if has_sab else []) + [
        VEHICLES.get(v["type"], {}).get("name", v["type"]) for v in scenario.get("vehicles", [])
    ]
    break_count = 0
    for ev in raw_events or []:
        parts = ev.split()
        if len(parts) < 2:
            continue
        try:
            t_sec = float(parts[0])
        except Exception:
            t_sec = 0.0
        tick = int(round(t_sec * 30.0))
        kind = parts[1]
        if kind == "BREAK":
            break_count += 1
            if break_count <= 8:
                out.append({"t": tick, "text": f"杆件 #{parts[2]} 断裂"})
        elif kind == "VARRIVE" and len(parts) >= 3:
            vi = int(parts[2])
            nm = vnames[vi] if vi < len(vnames) else f"车#{vi}"
            out.append({"t": tick, "text": f"{nm} 完好到达终点"})
        elif kind == "VFAIL" and len(parts) >= 4:
            vi = int(parts[2])
            nm = vnames[vi] if vi < len(vnames) else f"车#{vi}"
            why = FAIL_REASONS.get(int(parts[3]), "失败")
            out.append({"t": tick, "text": f"{nm} 失败（{why}）"})
        elif kind == "SHIPHIT":
            out.append({"t": tick, "text": "过境货轮撞击桥梁！"})
        elif kind == "ACT" and len(parts) >= 5:
            if parts[2] == "hyd":
                out.append({"t": tick, "text": f"液压组 #{parts[3]} 伸缩至 {parts[4]}×"})
            elif parts[2] == "light":
                st_txt = "红灯" if float(parts[4]) > 0.5 else "绿灯"
                out.append({"t": tick, "text": f"红绿灯 #{parts[3]} 切换为{st_txt}"})
        elif kind == "ANOMALY" and len(parts) >= 3:
            out.append({"t": tick, "text": f"物理异常：{ANOMALY.get(int(parts[2]), parts[2])}"})
    if break_count > 8:
        out.append({"t": out[-1]["t"] if out else 0, "text": f"共 {break_count} 根杆件断裂"})
    return out


def pack_native_bridge_payload(lv, P, scenario, parts, cons, vlist, res, raw_frames, title, sub, sab=None):
    frames_obj = [
        {
            "t": round(t, 4),
            "p": [round(x, 3) for x in pos],
            "s": st,
            "v": vs,
            "l": ls,
        }
        for (t, pos, st, vs, ls) in raw_frames
    ]
    groups = {str(i): g for i, g in enumerate(P["groups"])}
    if sab is not None:
        for g, gi in (sab.get("group_ids") or {}).items():
            groups[str(gi)] = "捣蛋车" + g
    rep = {
        "level": level_view(lv),
        "scenario": scenario,
        "particles": [{"k": p[4], "o": p[5], "r": p[3]} for p in parts],
        "members": [[c[0], c[1], c[2], c[8]] for c in cons],
        "n_anchor": P["n_anchor"],
        "vehicles": [
            {
                "type": v.get("type", "saboteur"),
                "dir": v["dir"],
                "depart": v["depart"],
                "mass": v["mass"],
                "sab": v["sab"],
                "p0": v["p0"],
            }
            for v in vlist
        ],
        "lights": P["lights"],
        "ship": (dict(lv["ship"], t=float(scenario["ship"]["t"])) if lv.get("ship") and scenario.get("ship") else None),
        "frames": frames_obj,
        "events": res.get("events", []),
        "result": summarize_bridge_result(res, scenario, has_sab=(sab is not None)),
        "cost": P["cost"],
        "design": P.get("raw"),
        "groups": groups,
        "sensor_ids": [s.get("id") for s in (P.get("raw") or {}).get("sensors", [])],
        "light_ids": [l.get("id") for l in (P.get("raw") or {}).get("lights", [])],
        "meta": {"title": title, "sub": sub},
    }
    if sab is not None:
        rep["sab_design"] = sab.get("raw")
    return rep


class ArenaReferee:
    VIEWER_TEMPLATES = [
        {"key": "3d", "label": "3D 小剧场（原版高精）", "path": "viewer/theater3d_player.html?ss=1&fps=30"},
        {"key": "2d", "label": "2D 受力分析仪", "path": "viewer/viewer2d.html"},
    ]

    def _load_json_pkg(self, rel_path):
        txt = ENGINE_API.get_package_file(rel_path)
        if txt is None:
            raise RuntimeError(f"Missing package file: {rel_path}")
        return json.loads(txt)

    def _level_id_from_map(self, map_name):
        if map_name == "final":
            return "final"
        if map_name.startswith("level"):
            return map_name[5:]
        return map_name

    def setup(self, mode_key, map_name, seed, participants):
        self.mode_key = mode_key
        self.map_name = map_name
        self.seed = seed
        self.participants = participants
        self.lv_id = self._level_id_from_map(map_name)
        self.lv = self._load_json_pkg(f"levels/level{self.lv_id}.json")
        self.res_payload = None
        return {
            "headers": [f"BRIDGE {mode_key} {map_name}\n" for _ in participants],
            "world": {"width": 40.0, "depth": 8.0, "height": 20.0, "default_camera": "side"},
            "actors_meta": [],
            "tick_rate": 30,
            "theme": "canyon" if self.lv_id == "2" else "river",
        }

    def observe(self, seat):
        return f"BRIDGE {self.mode_key} {self.map_name}\n"

    def _run_sim_once(self, sim_text, parts, cons, capture_frames=True):
        """Single-pass native C++17 bridge_sim execution capturing both stdout verdict and full 30fps frames.txt!"""
        if capture_frames:
            r = ENGINE_API.run_native(
                "",
                args=["in.txt", "frames.txt"],
                extra_files={"in.txt": sim_text},
                output_files=["frames.txt"],
                timeout_sec=35,
            )
        else:
            r = ENGINE_API.run_native(
                "",
                args=["in.txt"],
                extra_files={"in.txt": sim_text},
                timeout_sec=35,
            )
        if not r.get("ok") or r.get("returncode") != 0:
            res = dict(
                ok=False, anomaly=3, shiphit=False, t_end=0.0, vehicles=[],
                broken=0, peak=[], events=[], err=r.get("error") or r.get("stderr", ""),
            )
            return res, []
        res = parse_sim_out(r.get("stdout", ""))
        raw_frames = []
        if capture_frames:
            ftxt = (r.get("output_files") or {}).get("frames.txt", "")
            raw_frames = parse_raw_frames(ftxt, len(parts), len(cons))
        return res, raw_frames

    def _pack_custom_replay(self, payload, sidebar_events):
        return {
            "protocol": "custom-html-v1",
            "arena_slug": "bridge",
            "mode": self.mode_key,
            "map_name": self.map_name,
            "seed": self.seed,
            "tick_rate": 30,
            "viewer_templates": self.VIEWER_TEMPLATES,
            "payload": payload,
            "events": sidebar_events,
        }

    def _eval_campaign(self, raw_actions):
        bundle = extract_bundle(raw_actions[0] if raw_actions else "")
        fname = f"level{self.lv_id}.json"
        raw_txt = bundle.get(fname)
        lv = self.lv
        ref_cost = REF_COSTS.get(self.lv_id, 10000.0)
        samples = [self._load_json_pkg(f"levels/{sp}") for sp in lv.get("samples", [])]
        n_samples = len(samples)
        p_name = self.participants[0].get("name", "Player")

        P = None
        err_msg = ""
        if raw_txt is None:
            err_msg = f"未提交 {fname}"
        else:
            try:
                design_obj = _loads_strict(raw_txt) if isinstance(raw_txt, str) else raw_txt
                P = parse_design(lv, design_obj)
            except DesignError as e:
                err_msg = str(e)

        if P is None:
            summary = f"第 {self.lv_id} 关「{lv['name']}」设计不合法/未提交：{err_msg}（得分 0.00）"
            empty_payload = {
                "level": level_view(lv),
                "frames": [],
                "meta": {"title": f"第 {self.lv_id} 关 · {lv['name']}", "sub": summary, "error": err_msg},
            }
            ev_list = [{"t": 0, "text": f"设计未通过校验：{err_msg}"}]
            self.res_payload = {
                "winner_seats": [],
                "winner_team": None,
                "ranks": [1],
                "scores": [0.0],
                "stats": [{
                    "seat": 0, "level": self.lv_id, "valid": 0, "passed_level": 0,
                    "scenarios_passed": 0, "scenarios_total": n_samples, "cost": 0.0, "broken": 0,
                }],
                "events": ev_list,
                "duration_steps": 1,
                "summary": summary,
                "replay_doc": self._pack_custom_replay(empty_payload, ev_list),
            }
            return

        # Single-pass authoritative scoring + 30fps replay capture on ALL official scenarios
        results = []
        for idx, sc in enumerate(samples):
            sim_text, parts, cons, vlist = build_sim(lv, P, sc, sab=None, rec_every=2)
            r, raw_frames = self._run_sim_once(sim_text, parts, cons, capture_frames=True)
            results.append((idx, sc, r, parts, cons, vlist, raw_frames))

        passed_cnt = sum(1 for item in results if item[2]["ok"])
        all_passed = (passed_cnt == n_samples and n_samples > 0)
        score = round(100.0 * ref_cost / P["cost"], 2) if all_passed else 0.0
        total_broken = sum(item[2]["broken"] for item in results)

        # Pick best sample for visual replay: first failing sample if any failed, else the last (most dramatic) sample
        chosen = results[-1]
        for item in results:
            if not item[2]["ok"]:
                chosen = item
                break
        rep_idx, rep_sc, rep_res, parts, cons, vlist, raw_frames = chosen

        title = f"第 {self.lv_id} 关 · {lv['name']} · {p_name}"
        sub = f"造价 {P['cost']:.0f} / 预算 {lv['budget']} · {'过关' if all_passed else '未通过'} ({passed_cnt}/{n_samples}) · 得分 {score:.2f}"
        native_rep = pack_native_bridge_payload(
            lv, P, rep_sc, parts, cons, vlist, rep_res, raw_frames, title, sub, sab=None,
        )
        sc_note = f"当前展示场景 {rep_idx + 1}/{n_samples}：{rep_sc.get('name', f'sample{rep_idx + 1}')}"
        sidebar_events = format_sidebar_events(rep_res["events"], rep_sc, has_sab=False, header_note=sc_note)

        summary = (
            f"第 {self.lv_id} 关「{lv['name']}」{'通过' if all_passed else '未通过'} ({passed_cnt}/{n_samples}) | "
            f"造价 {P['cost']:.2f} / 预算 {lv['budget']} (参考 {ref_cost:.2f}) | 得分 {score:.2f}"
        )
        self.res_payload = {
            "winner_seats": [0] if all_passed else [],
            "winner_team": None,
            "ranks": [1],
            "scores": [score],
            "stats": [{
                "seat": 0, "level": self.lv_id, "valid": 1, "passed_level": 1 if all_passed else 0,
                "scenarios_passed": passed_cnt, "scenarios_total": n_samples,
                "cost": P["cost"], "ref_cost": ref_cost, "broken": total_broken,
            }],
            "events": sidebar_events,
            "duration_steps": max(1, len(raw_frames)),
            "summary": summary,
            "replay_doc": self._pack_custom_replay(native_rep, sidebar_events),
        }

    def _eval_final_duel(self, raw_actions):
        b_bundle = extract_bundle(raw_actions[0] if len(raw_actions) > 0 else "")
        s_bundle = extract_bundle(raw_actions[1] if len(raw_actions) > 1 else "")
        lv = self.lv
        sc = dict(name="决赛车队", vehicles=lv["convoy"])
        b_name = self.participants[0].get("name", "Seat0")
        s_name = self.participants[1].get("name", "Seat1")

        P, b_err = None, ""
        b_txt = b_bundle.get("final_bridge.json")
        if b_txt is None:
            b_err = "未提交 final_bridge.json"
        else:
            try:
                P = parse_design(lv, _loads_strict(b_txt) if isinstance(b_txt, str) else b_txt)
            except DesignError as e:
                b_err = str(e)

        S, s_err = None, ""
        s_txt = s_bundle.get("saboteur.json")
        if s_txt is None:
            s_err = "未提交 saboteur.json"
        else:
            try:
                S = parse_sab(lv, _loads_strict(s_txt) if isinstance(s_txt, str) else s_txt)
            except DesignError as e:
                s_err = str(e)

        if P is None or S is None:
            if P is None and S is None:
                scores, winners, ranks = [0.0, 0.0], [], [1, 1]
                verdict = f"双方设计均不合法 ({b_err} / {s_err})"
                held, breached = 0, 0
            elif P is None:
                scores, winners, ranks = [0.0, 100.0], [1], [2, 1]
                verdict = f"桥方设计不合法 ({b_err})，捣蛋车方胜"
                held, breached = 0, 1
            else:
                scores, winners, ranks = [100.0, 0.0], [0], [1, 2]
                verdict = f"捣蛋车不合法 ({s_err})，桥方守住"
                held, breached = 1, 0
            empty_payload = {
                "level": level_view(lv),
                "frames": [],
                "meta": {"title": f"第 7 关攻防 · {b_name} vs {s_name}", "sub": verdict, "error": verdict},
            }
            ev_list = [{"t": 0, "text": verdict}]
            self.res_payload = {
                "winner_seats": winners,
                "winner_team": None,
                "ranks": ranks,
                "scores": scores,
                "stats": [
                    {"seat": 0, "role": "bridge", "bridge_held": held, "sab_breached": 0, "cost": P["cost"] if P else 0.0},
                    {"seat": 1, "role": "saboteur", "bridge_held": 0, "sab_breached": breached, "cost": S["cost"] if S else 0.0},
                ],
                "events": ev_list,
                "duration_steps": 1,
                "summary": f"桥({b_name}) vs 捣蛋车({s_name})：{verdict}",
                "replay_doc": self._pack_custom_replay(empty_payload, ev_list),
            }
            return

        # Single-pass authoritative duel simulation + 30fps replay capture
        sab = sab_vehicle(lv, S, lv["sab_depart"])
        sab["raw"] = S.get("raw")
        sab["group_ids"] = S.get("group_ids")
        sim_text, parts, cons, vlist = build_sim(lv, P, sc, sab=sab, rec_every=2)
        res, raw_frames = self._run_sim_once(sim_text, parts, cons, capture_frames=True)

        sv = res["vehicles"][0] if res["vehicles"] else dict(status=3, reason=7, t=0.0)
        std_vs = res["vehicles"][1:]
        sab_arrived = (sv["status"] == 2 and sv["t"] <= lv["sab_deadline"] + 1e-9)
        anomaly = res["anomaly"]

        if anomaly:
            base_text, b_parts, b_cons, _ = build_sim(lv, P, sc, sab=None, rec_every=2)
            base_res, _ = self._run_sim_once(base_text, b_parts, b_cons, capture_frames=False)
            if base_res["anomaly"]:
                scores, winners, ranks = [0.0, 0.0], [], [1, 1]
                held, breached = 0, 0
                verdict = "物理异常且桥基线亦异常，双方不得分"
            else:
                scores, winners, ranks = [100.0, 0.0], [0], [1, 2]
                held, breached = 1, 0
                verdict = "捣蛋车触发物理异常，判桥方守住"
        else:
            convoy_ok = (len(std_vs) == len(lv["convoy"]) and all(v["status"] == 2 for v in std_vs))
            if convoy_ok:
                scores, winners, ranks = [100.0, 0.0], [0], [1, 2]
                held, breached = 1, 0
                verdict = f"车队全部到达，桥方({b_name})守住！"
            else:
                scores, winners, ranks = [0.0, 100.0], [1], [2, 1]
                held, breached = 0, 1
                arr_c = sum(1 for v in std_vs if v["status"] == 2)
                verdict = f"车队仅 {arr_c}/{len(lv['convoy'])} 辆到达，捣蛋车({s_name})攻破！"

        title = f"第 7 关攻防 · 桥[{b_name}] vs 捣蛋车[{s_name}]"
        sub = f"{verdict} · 桥造价 {P['cost']:.0f} · 捣蛋车 {S['mass']:.0f}kg"
        native_rep = pack_native_bridge_payload(
            lv, P, sc, parts, cons, vlist, res, raw_frames, title, sub, sab=sab,
        )
        sidebar_events = format_sidebar_events(res["events"], sc, has_sab=True, header_note=verdict)

        self.res_payload = {
            "winner_seats": winners,
            "winner_team": None,
            "ranks": ranks,
            "scores": scores,
            "stats": [
                {"seat": 0, "role": "bridge", "bridge_held": held, "sab_breached": 0, "cost": P["cost"], "broken": res["broken"]},
                {"seat": 1, "role": "saboteur", "bridge_held": 0, "sab_breached": breached, "cost": S["cost"], "sab_arrived": 1 if sab_arrived else 0},
            ],
            "events": sidebar_events,
            "duration_steps": max(1, len(raw_frames)),
            "summary": f"桥({b_name}, 造价{P['cost']:.0f}) vs 捣蛋车({s_name}, {S['mass']:.0f}kg)：{verdict}",
            "replay_doc": self._pack_custom_replay(native_rep, sidebar_events),
        }

    def step(self, raw_actions):
        if self.mode_key == "campaign":
            self._eval_campaign(raw_actions)
        else:
            self._eval_final_duel(raw_actions)
        return True, None

    def result(self):
        return self.res_payload
