import json
import random

SIZE = 20
MAX_STEPS = 240
TICK_RATE = 8
DIRECTIONS = {"U": (0, -1), "R": (1, 0), "D": (0, 1), "L": (-1, 0)}
OPPOSITE = {"U": "D", "R": "L", "D": "U", "L": "R"}
COLORS = ["#2559B8", "#BD304B", "#24835C", "#9A6317"]


class ArenaReferee:
    def setup(self, mode_key, map_name, seed, participants):
        starts = [(4, 4, "R"), (15, 15, "L")]
        if mode_key == "ffa4":
            starts = [(4, 4, "R"), (15, 4, "D"), (15, 15, "L"), (4, 15, "U")]

        self.tick = 0
        self.rng = random.Random(seed)
        self.directions = [direction for _, _, direction in starts]
        self.bodies = []
        for x, y, direction in starts:
            dx, dy = DIRECTIONS[direction]
            self.bodies.append([(x - i * dx, y - i * dy) for i in range(3)])
        self.last_lengths = [3] * len(starts)
        self.death_ticks = [None] * len(starts)
        self.eaten = [0] * len(starts)
        self.names = [p.get("name") or f"AI {i + 1}" for i, p in enumerate(participants)]
        self.events = []
        self.food = self.spawn_food()
        self.frames = [self.snapshot()]
        return {
            "headers": [
                json.dumps({"seat": seat, "width": SIZE, "height": SIZE, "max_steps": MAX_STEPS}) + "\n"
                for seat in range(len(starts))
            ],
            "world": {
                "width": SIZE,
                "depth": SIZE,
                "height": 1,
                "default_camera": "top",
                "sky_color": "#FFFFFF",
                "floor_color": "#FFFFFF",
                "wall_color": "#FFFFFF",
                "grass_color": "#FFFFFF",
                "pit_color": "#FFFFFF",
                "show_water": False,
                "grid": {"nx": SIZE, "ny": SIZE, "cells": [[0] * SIZE for _ in range(SIZE)]},
            },
            "actors_meta": [],
            "prop_defs": {},
            "tick_rate": TICK_RATE,
        }

    def spawn_food(self):
        occupied = {point for body in self.bodies for point in body}
        empty = [(x, y) for y in range(SIZE) for x in range(SIZE) if (x, y) not in occupied]
        return self.rng.choice(empty) if empty else None

    def snapshot(self):
        return {"tick": self.tick, "food": self.food, "bodies": self.bodies.copy()}

    def observe(self, seat):
        return json.dumps({
            "tick": self.tick,
            "food": self.food,
            "snakes": [
                {"body": body, "direction": direction}
                for body, direction in zip(self.bodies, self.directions)
            ],
        }, separators=(",", ":")) + "\n"

    def tiles(self):
        tiles = {}
        if self.food is not None:
            tiles[self.food] = "#17212D"
        for seat, body in enumerate(self.bodies):
            for point in body:
                tiles[point] = COLORS[seat]
        return tiles

    def step(self, raw_actions):
        previous_tiles = self.tiles() if self.tick else {}
        self.tick += 1
        heads = {}
        occupied = set()
        growing = set()
        for seat, body in enumerate(self.bodies):
            if not body:
                continue
            direction = self.directions[seat]
            action = raw_actions[seat]
            if isinstance(action, str):
                action = action.strip().upper()
                if action in DIRECTIONS and action != OPPOSITE[direction]:
                    direction = action
            self.directions[seat] = direction
            x, y = body[0]
            dx, dy = DIRECTIONS[direction]
            head = (x + dx, y + dy)
            heads[seat] = head
            if head == self.food:
                growing.add(seat)
                occupied.update(body)
            else:
                occupied.update(body[:-1])

        ate = False
        for seat, point in heads.items():
            x, y = point
            if not (0 <= x < SIZE and 0 <= y < SIZE) or point in occupied or list(heads.values()).count(point) > 1:
                self.death_ticks[seat] = self.tick
                self.bodies[seat] = []
                self.events.append({"t": self.tick, "type": "elimination", "seat": seat,
                                    "text": f"{self.names[seat]} 出局"})
            elif seat in growing:
                self.bodies[seat] = [point] + self.bodies[seat]
                self.last_lengths[seat] += 1
                self.eaten[seat] += 1
                ate = True
            else:
                self.bodies[seat] = [point] + self.bodies[seat][:-1]

        if ate:
            self.food = self.spawn_food()
        self.frames.append(self.snapshot())
        alive = sum(bool(body) for body in self.bodies)
        done = alive <= 1 or self.tick >= MAX_STEPS
        tiles = self.tiles()
        updates = [
            [x, y, tiles.get((x, y), "#FFFFFF")]
            for x, y in sorted(previous_tiles.keys() | tiles.keys())
            if previous_tiles.get((x, y)) != tiles.get((x, y))
        ]
        return done, {"t": self.tick, "tile_updates": updates, "hud": {"alive": alive}}

    def result(self):
        scores = [
            MAX_STEPS + length if death is None else death
            for length, death in zip(self.last_lengths, self.death_ticks)
        ]
        ranks = [1 + sum(other > score for other in scores) for score in scores]
        winners = [seat for seat, rank in enumerate(ranks) if rank == 1]
        winner_names = "、".join(self.names[seat] for seat in winners)
        return {
            "winner_seats": winners,
            "winner_team": winners[0] if len(winners) == 1 else None,
            "ranks": ranks,
            "scores": scores,
            "stats": [
                {"seat": seat, "length": length, "food": self.eaten[seat],
                 "survived_steps": self.tick if self.death_ticks[seat] is None else self.death_ticks[seat]}
                for seat, length in enumerate(self.last_lengths)
            ],
            "events": self.events,
            "duration_steps": self.tick,
            "summary": f"{winner_names}获胜" if len(winners) == 1 else f"{winner_names}并列第一",
            "replay_doc": {
                "protocol": "custom-html-v1",
                "viewer_template": "viewer/index.html",
                "payload": {
                    "size": SIZE,
                    "tick_rate": TICK_RATE,
                    "colors": COLORS[:len(self.names)],
                    "names": self.names,
                    "frames": self.frames,
                    "ranks": ranks,
                },
            },
        }
