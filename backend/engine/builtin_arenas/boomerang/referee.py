"""Universal ArenaReferee implementation for Boomerang Brawl (dartfu-v3).

Bridges exact dart_engine physics to the Universal 3D Voxel Scene-Graph Replay Protocol (voxel-scene-v1).
"""
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings

from .dart_engine import (
    BoomerangGame,
    C_FLOOR,
    C_GRASS,
    C_PIT,
    C_WALL,
    CELL,
    Config,
    D_BACK,
    D_CALL,
    D_GONE,
    D_GROUND,
    D_HAND,
    D_OUT,
    D_RISE,
    DartMap,
    M_DUEL,
    M_FFA,
    M_TEAM,
    S_DASH,
    S_DEAD,
    S_FREE,
    S_KICK,
    S_KICKED,
    S_RECALL,
    S_SLASH,
    S_SLASHED,
    S_STUN,
    S_THROW,
    S_THROWN,
    collapse_state,
    parse_action,
    parse_map,
)

MODE_KEY_TO_INT = {
    "duel": M_DUEL,
    "ffa4": M_FFA,
    "team4v4": M_TEAM,
}

# Authentic color palettes derived from meow-ai-arena/boomerang/renderer/src/themes.py
THEME_COLORS: Dict[str, Dict[str, str]] = {
    "meadow": {
        "sky_color": "#D4ECFA",
        "floor_color": "#94C860",
        "floor_alt": "#88BE56",
        "wall_color": "#D8C29C",
        "wall_top": "#8DC25E",
        "grass_color": "#4E9A4E",
        "pit_color": "#4B7DA8",
    },
    "blossom": {
        "sky_color": "#DCEFFA",
        "floor_color": "#9CC86A",
        "floor_alt": "#90BE60",
        "wall_color": "#E6CFC2",
        "wall_top": "#F7BBD0",
        "grass_color": "#58A85A",
        "pit_color": "#6498C8",
    },
    "heath": {
        "sky_color": "#DCE5EE",
        "floor_color": "#96B260",
        "floor_alt": "#8AA656",
        "wall_color": "#B8C2D2",
        "wall_top": "#DCE2EA",
        "grass_color": "#7E5CA2",
        "pit_color": "#5B6A8E",
    },
    "sunset": {
        "sky_color": "#FBD6B6",
        "floor_color": "#B2BE56",
        "floor_alt": "#A4B24C",
        "wall_color": "#E29466",
        "wall_top": "#F8CE88",
        "grass_color": "#7E943E",
        "pit_color": "#8E5E96",
    },
    "ruins": {
        "sky_color": "#D2E8EE",
        "floor_color": "#92BE6C",
        "floor_alt": "#C8C2AE",
        "wall_color": "#D4C29A",
        "wall_top": "#EDE0BA",
        "grass_color": "#4E9454",
        "pit_color": "#687096",
    },
    "glacier": {
        "sky_color": "#D8EBF8",
        "floor_color": "#E2EFF8",
        "floor_alt": "#D0E4F4",
        "wall_color": "#96CEF0",
        "wall_top": "#F4FBFF",
        "grass_color": "#C9A65E",
        "pit_color": "#4A78B8",
    },
    "dunes": {
        "sky_color": "#BFE2FA",
        "floor_color": "#EED696",
        "floor_alt": "#E4C882",
        "wall_color": "#E6A066",
        "wall_top": "#FCD89C",
        "grass_color": "#74A452",
        "pit_color": "#7A5E92",
    },
    "canyon": {
        "sky_color": "#C2E0F6",
        "floor_color": "#DF9662",
        "floor_alt": "#D08452",
        "wall_color": "#C46642",
        "wall_top": "#F2B280",
        "grass_color": "#88964A",
        "pit_color": "#6E4278",
    },
    "oldtown": {
        "sky_color": "#D4E6F4",
        "floor_color": "#C6C4BC",
        "floor_alt": "#B6B4AC",
        "wall_color": "#C99672",
        "wall_top": "#B8604A",
        "grass_color": "#609658",
        "pit_color": "#4E8AB8",
    },
    "forest": {
        "sky_color": "#C8E4DE",
        "floor_color": "#6FA856",
        "floor_alt": "#62984B",
        "wall_color": "#7A563E",
        "wall_top": "#4A8C4E",
        "grass_color": "#3C7A42",
        "pit_color": "#3A5A6E",
    },
}

# L-shaped voxel boomerang prop (in local voxel units)
BOOMERANG_PROP_DEF = {
    "kind": "voxel_mesh",
    "scale": 0.085,
    "voxels": [
        [0, 0, 0, "#FFFFFF"],
        [1, 0, 0, "#FFFFFF"],
        [2, 0, 0, "#FFFFFF"],
        [3, 0, 0, "#FFD166"],
        [4, 0, 0, "#FFD166"],
        [0, 0, 1, "#FFFFFF"],
        [0, 0, 2, "#FFFFFF"],
        [0, 0, 3, "#FFD166"],
        [0, 0, 4, "#FFD166"],
        [1, 0, 1, "#FFFFFF"],
    ],
}

_MAP_CACHE: Dict[str, DartMap] = {}


def load_boomerang_map(map_name: str) -> DartMap:
    if map_name in _MAP_CACHE:
        return _MAP_CACHE[map_name]
    maps_dir = Path(settings.BUILTIN_ASSETS_DIR) / "maps" / "boomerang"
    path = maps_dir / f"{map_name}.txt"
    if not path.exists():
        path = maps_dir / "twinlakes.txt"
    text = path.read_text(encoding="utf-8")
    m = parse_map(text)
    _MAP_CACHE[map_name] = m
    return m


def _player_anim(P) -> Tuple[str, str]:
    if not P.alive or P.st == S_DEAD:
        return "ko", "tight"
    if P.st in (S_THROW, S_THROWN):
        return "throw", "tight"
    if P.st in (S_SLASH, S_SLASHED):
        return "slash", "tight"
    if P.st in (S_KICK, S_KICKED):
        return "kick", "tight"
    if P.st == S_DASH:
        return "dash", "tight"
    if P.st == S_STUN:
        return "stun", "tight"
    if P.st == S_RECALL:
        return "recall", "open"
    if abs(P.vx) + abs(P.vy) >= 20:
        return "run", "open"
    return "idle", "open"


class BoomerangReferee:
    """Universal ArenaReferee wrapping BoomerangGame."""

    def __init__(self):
        self.game: Optional[BoomerangGame] = None
        self.participants: List[Dict[str, Any]] = []
        self.mode_key: str = "duel"
        self.map_name: str = "twinlakes"
        self.replay_events: List[Dict[str, Any]] = []

    def setup(self, mode_key: str, map_name: str, seed: int, participants: List[Dict[str, Any]]) -> Dict[str, Any]:
        self.mode_key = mode_key
        self.map_name = map_name
        self.participants = participants
        self.replay_events = []

        mode_int = MODE_KEY_TO_INT.get(mode_key, M_DUEL)
        game_map = load_boomerang_map(map_name)
        if not game_map.modes[mode_int]:
            fallback = "hourglass" if mode_int == M_TEAM else "twinlakes"
            game_map = load_boomerang_map(fallback)
            self.map_name = fallback

        cf = Config(mode=mode_int)
        self.game = BoomerangGame(cf, game_map, seed=seed)

        headers = [self.game.protocol_header(seat=i) for i in range(self.game.n)]
        theme_key = game_map.theme if game_map.theme in THEME_COLORS else "meadow"
        tcol = THEME_COLORS[theme_key]

        cells_2d = [
            [game_map.at(x, y) for x in range(game_map.nx)]
            for y in range(game_map.ny)
        ]
        waves_2d = [
            [game_map.wave(x, y) for x in range(game_map.nx)]
            for y in range(game_map.ny)
        ]

        world = {
            "width": game_map.width() / 1000.0,
            "depth": game_map.height() / 1000.0,
            "cell_size": CELL / 1000.0,
            **tcol,
            "grid": {
                "nx": game_map.nx,
                "ny": game_map.ny,
                "cells": cells_2d,
                "collapse_waves": waves_2d,
            },
            "custom_blocks": [],
        }

        actors_meta = [
            {
                "seat": i,
                "name": participants[i]["name"],
                "team": int(self.game.p[i].team),
                "color": participants[i].get("color", "#0F62FE"),
                "voxel_slug": participants[i].get("voxel_slug", "deepseek"),
            }
            for i in range(self.game.n)
        ]

        return {
            "headers": headers,
            "world": world,
            "actors_meta": actors_meta,
            "prop_defs": {"boomerang": BOOMERANG_PROP_DEF},
            "tick_rate": 20,
            "theme": theme_key,
            "initial_frame": self._build_frame(),
        }

    def observe(self, seat: int) -> Optional[str]:
        assert self.game is not None
        if not self.game.p[seat].alive:
            return None
        return self.game.observe_text(seat)

    def step(self, raw_actions: List[Optional[str]]) -> Tuple[bool, Dict[str, Any]]:
        assert self.game is not None
        parsed = []
        for i in range(self.game.n):
            raw = raw_actions[i] if i < len(raw_actions) else None
            if raw is None:
                if self.game.p[i].alive and not self.game.p[i].retired:
                    self.game.retire(i)
                parsed.append(parse_action(None, self.game.cf))
            else:
                parsed.append(parse_action(raw, self.game.cf))

        self.game.step(parsed)
        frame = self._build_frame()
        return self.game.over, frame

    def experience_frame(self, seat: int, frame: Dict[str, Any]) -> Dict[str, Any]:
        g = self.game
        assert g is not None
        hidden = {k for k in range(g.n) if not g.can_see(seat, k)}
        hidden_props = {f"dart_{k}" for k in hidden if g.d[k].st == D_HAND}
        return {
            **frame,
            "actors": [a for a in frame["actors"] if a["seat"] not in hidden],
            "props": [p for p in frame["props"] if p["id"] not in hidden_props],
        }

    def _build_frame(self) -> Dict[str, Any]:
        g = self.game
        assert g is not None
        fallen, warn = collapse_state(g.cf, g.map, g.t)

        actors = []
        props = []
        fx = []

        for k in range(g.n):
            P = g.p[k]
            anim, face = _player_anim(P)
            if g.over and P.alive:
                anim, face = "victory", "happy"
            # Convert dart (x right, y down, mm) -> Three.js (x right, y up, z down, meters)
            # In dart.hpp: face 0 = +x, 9000 = +y (+z in Three.js).
            # Voxel avatar faces -Y in voxkit -> +Z in Three.js before yaw.
            # So yaw = atan2(dx, dz) = pi/2 - face_rad
            face_rad = (P.face / 100.0) * math.pi / 180.0
            yaw = round(math.pi / 2.0 - face_rad, 3)

            y_pos = 0.0
            if not P.alive and P.cause == 3:
                # Falling into pit animation
                dt_fall = max(0, g.t - P.dead_t)
                y_pos = round(max(-4.5, -0.05 * dt_fall * dt_fall), 3)

            actors.append(
                {
                    "seat": k,
                    "x": round(P.x / 1000.0, 3),
                    "y": y_pos,
                    "z": round(P.y / 1000.0, 3),
                    "yaw": yaw,
                    "alive": bool(P.alive),
                    "anim": anim,
                    "face": face,
                    "stealth": bool(P.alive and g.in_grass(k) and P.expose == 0),
                    "cd": int(P.cd),
                    "kills": int(P.kills),
                    "has_dart": g.d[k].st == D_HAND,
                }
            )

            D = g.d[k]
            if D.st != D_GONE:
                color = self.participants[k].get("color", "#0F62FE")
                if D.st == D_HAND:
                    # Held beside right/left hand
                    hand_x = (P.x + math.cos(face_rad + 0.6) * 320) / 1000.0
                    hand_z = (P.y + math.sin(face_rad + 0.6) * 320) / 1000.0
                    props.append(
                        {
                            "id": f"dart_{k}",
                            "def": "boomerang",
                            "x": round(hand_x, 3),
                            "y": 0.48,
                            "z": round(hand_z, 3),
                            "yaw": yaw,
                            "spin": 0.0,
                            "color": color,
                            "trail": False,
                        }
                    )
                elif D.st in (D_OUT, D_BACK, D_CALL):
                    props.append(
                        {
                            "id": f"dart_{k}",
                            "def": "boomerang",
                            "x": round(D.x / 1000.0, 3),
                            "y": 0.66,
                            "z": round(D.y / 1000.0, 3),
                            "yaw": round((g.t * 0.95) % (2 * math.pi), 3),
                            "spin": 18.0,
                            "color": color,
                            "trail": True,
                            "glow": D.st == D_CALL,
                        }
                    )
                elif D.st in (D_GROUND, D_RISE):
                    lift = 0.08 if D.st == D_GROUND else 0.08 + 0.35 * (1.0 - D.left / max(1, g.cf.recall_pre))
                    props.append(
                        {
                            "id": f"dart_{k}",
                            "def": "boomerang",
                            "x": round(D.x / 1000.0, 3),
                            "y": round(lift, 3),
                            "z": round(D.y / 1000.0, 3),
                            "yaw": round((g.t * 0.4) % (2 * math.pi), 3) if D.st == D_RISE else 0.4,
                            "spin": 8.0 if D.st == D_RISE else 0.0,
                            "color": color,
                            "trail": False,
                            "glow": D.st == D_RISE,
                        }
                    )

        for ev in g.step_events:
            kind = ev["kind"]
            if kind == "swing":
                ang = math.atan2(ev["ay"], ev["ax"])
                fx.append(
                    {
                        "kind": "slash_arc",
                        "x": round(ev["x"] / 1000.0, 3),
                        "y": 0.55,
                        "z": round(ev["y"] / 1000.0, 3),
                        "yaw": round(math.pi / 2.0 - ang, 3),
                        "radius": 1.5,
                        "color": "#FFFFFF" if ev["slash"] else "#FFD166",
                    }
                )
            elif kind == "block":
                fx.append(
                    {
                        "kind": "ring",
                        "x": round(ev["x"] / 1000.0, 3),
                        "y": 0.65,
                        "z": round(ev["y"] / 1000.0, 3),
                        "radius": 1.1,
                        "color": "#38BDF8",
                    }
                )
                self.replay_events.append(
                    {"t": g.t, "kind": "block", "text": f"{self.participants[ev['actor']]['name']} 挥砍挡落飞镖"}
                )
            elif kind == "clash":
                fx.append(
                    {
                        "kind": "burst",
                        "x": round(ev["x"] / 1000.0, 3),
                        "y": 0.66,
                        "z": round(ev["y"] / 1000.0, 3),
                        "color": "#FACC15",
                        "count": 10,
                    }
                )
                self.replay_events.append({"t": g.t, "kind": "clash", "text": "双镖空中相撞双双落地"})
            elif kind == "kick_hit":
                fx.append(
                    {
                        "kind": "ring",
                        "x": round(ev["x"] / 1000.0, 3),
                        "y": 0.4,
                        "z": round(ev["y"] / 1000.0, 3),
                        "radius": 0.9,
                        "color": "#FB923C",
                    }
                )
            elif kind == "death":
                fx.append(
                    {
                        "kind": "burst",
                        "x": round(ev["x"] / 1000.0, 3),
                        "y": 0.6,
                        "z": round(ev["y"] / 1000.0, 3),
                        "color": "#EF4444",
                        "count": 16,
                    }
                )
                v_name = self.participants[ev["victim"]]["name"]
                kr = ev["killer"]
                cause_cn = {"dart": "飞镖击杀", "slash": "挥砍斩杀", "fall": "落坑出局"}.get(ev["cause"], ev["cause"])
                if kr >= 0:
                    k_name = self.participants[kr]["name"]
                    txt = f"{k_name} {cause_cn} {v_name}"
                else:
                    txt = f"{v_name} {cause_cn}"
                self.replay_events.append({"t": g.t, "kind": "death", "text": txt})
            elif kind == "collapse":
                self.replay_events.append({"t": g.t, "kind": "collapse", "text": f"第 {ev['wave'] + 1} 波地形塌陷"})

        return {
            "t": g.t,
            "collapsed_wave": fallen,
            "warn_wave": warn,
            "actors": actors,
            "props": props,
            "fx": fx,
            "hud": {
                "time_left": round(max(0, g.cf.steps - g.t) / 20.0, 1),
                "alive": sum(1 for P in g.p if P.alive),
                "collapsed_wave": fallen,
            },
        }

    def result(self) -> Dict[str, Any]:
        g = self.game
        assert g is not None
        ranks = g.ranks()
        scores = g.scores()
        min_rank = min(ranks) if ranks else 1
        winner_seats = [k for k in range(g.n) if ranks[k] == min_rank] if g.winner != -1 else []
        if g.cf.mode == M_FFA:
            # In FFA, whoever has highest rank (or tied 1st) is marked winner if sole survivor, or top scorer
            if len([k for k in range(g.n) if ranks[k] == 1]) == 1:
                winner_seats = [k for k in range(g.n) if ranks[k] == 1]
            else:
                max_s = max(scores)
                winner_seats = [k for k in range(g.n) if abs(scores[k] - max_s) < 1e-6]

        winner_team = int(g.winner) if (g.cf.mode == M_TEAM and g.winner >= 0) else None

        stats = [
            {
                "seat": k,
                "alive": bool(g.p[k].alive),
                "kills": int(g.p[k].kills),
                "cause": g.p[k].cause,
                "dead_t": int(g.p[k].dead_t),
                "throws": int(g.p[k].n_throw),
                "slashes": int(g.p[k].n_slash),
                "kicks": int(g.p[k].n_kick),
                "dashes": int(g.p[k].n_dash),
                "blocks": int(g.p[k].n_block),
                "clashes": int(g.p[k].n_clash),
            }
            for k in range(g.n)
        ]

        if not winner_seats:
            summary = f"平局（耗时 {g.t / 20.0:.1f}s）"
        else:
            w_names = "、".join(self.participants[s]["name"] for s in winner_seats)
            summary = f"{w_names} 获胜（耗时 {g.t / 20.0:.1f}s）"

        return {
            "winner_seats": winner_seats,
            "winner_team": winner_team,
            "ranks": ranks,
            "scores": scores,
            "stats": stats,
            "events": self.replay_events,
            "duration_steps": g.t,
            "summary": summary,
        }
