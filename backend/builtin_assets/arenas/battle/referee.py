
import base64
import gzip
import json
import math

REF_COSTS = {"level1": 335.0, "level2": 280.0, "level3": 410.0, "level4": 370.0, "level5": 400.0}

class ArenaReferee:
    def setup(self, mode_key, map_name, seed, participants):
        self.mode_key = mode_key
        self.map_name = map_name
        self.seed = seed
        self.participants = participants
        self.n = len(participants)
        return {
            "headers": ["" for _ in participants],
            "world": {"width": 80.0, "depth": 80.0, "sky_color": "#9ECBF0", "floor_color": "#7CB352"},
            "actors_meta": [],
            "prop_defs": {},
            "tick_rate": 15,
            "theme": "battle",
        }

    def observe(self, seat):
        return ""

    def step(self, raw_actions):
        sc_text = ENGINE_API.get_package_file(f"scenarios/{self.map_name}.json")
        extra_files = {"scenario.json": sc_text}
        args = ["run", "scenario.json"]
        names = []
        bot_seats = []
        file_key = self.map_name if self.mode_key == "campaign" else ("duel" if self.mode_key == "duel" else "melee")

        for i, raw in enumerate(raw_actions):
            try:
                bundle = json.loads(raw).get("files", {})
            except Exception:
                bundle = {}
            dep = bundle.get(f"{file_key}.json")
            if dep:
                fname = f"deploy_{i}.json"
                extra_files[fname] = dep
                args += ["--deploy", fname]
            else:
                args += ["--deploy", "-"]
            if (bundle.get("commander.cpp") or "").strip():
                bot_seats.append(i)
            names.append(self.participants[i].get("name", f"seat{i}").replace(",", "_"))

        rec_every = "4" if self.mode_key != "campaign" else "4"
        args += [
            "--names", ",".join(names),
            "--bot-seats", ",".join(str(s) for s in bot_seats) if bot_seats else "-",
            "--result", "result.json",
            "--replay", "replay.json",
            "--rec-every", rec_every,
        ]
        if bot_seats:
            self.native_res = ENGINE_API.run_native_with_bots(
                args=args,
                extra_files=extra_files,
                output_files=["result.json", "replay.json"],
                seat_bots=bot_seats,
                bot_step_timeout_ms=2000,
                bot_first_step_timeout_ms=10000,
                timeout_sec=45,
            )
        else:
            self.native_res = ENGINE_API.run_native(
                stdin_text="",
                args=args,
                extra_files=extra_files,
                output_files=["result.json", "replay.json"],
                timeout_sec=45,
            )
        return True, {"t": 1, "actors": [], "props": [], "fx": [], "hud": {"status": "done"}}

    def result(self):
        out_files = self.native_res.get("output_files") or {}
        try:
            sim = json.loads(out_files.get("result.json") or "{}")
        except Exception:
            sim = {}
        rep_txt = out_files.get("replay.json") or "{}"
        gz_b64 = base64.b64encode(gzip.compress(rep_txt.encode("utf-8"), compresslevel=6)).decode("ascii")

        if self.mode_key == "campaign":
            passed = bool(sim.get("passed", False))
            seats = sim.get("seats") or [{}]
            cost = float(seats[0].get("deploy_cost", 0.0) or 0.0)
            ref = REF_COSTS.get(self.map_name, 350.0)
            # Per-match display score vs reference; leaderboard uses scenario_relative_cost_log2 on stats['cost'] & stats['passed']!
            fallback_score = max(20.0, 100.0 - 25.0 * math.log2(max(1.0, cost) / ref)) if (passed and cost > 0) else 0.0
            scores = [round(min(100.0, fallback_score), 2)]
            ranks = [1]
            winners = [0] if passed else []
            stats = [{
                "seat": 0,
                "passed": passed,
                "passed_level": 1 if passed else 0,
                "cost": cost,
                "secs": float(sim.get("secs", 0.0) or 0.0),
                "digest": sim.get("digest", ""),
            }]
        elif self.mode_key == "duel":
            w = int(sim.get("winner", -1))
            if w == 0:
                scores, ranks, winners = [100.0, 0.0], [1, 2], [0]
            elif w == 1:
                scores, ranks, winners = [0.0, 100.0], [2, 1], [1]
            else:
                scores, ranks, winners = [50.0, 50.0], [1, 1], [0, 1]
            stats = [
                {"seat": i, "win": 1 if w == i else 0, "draw": 1 if w < 0 else 0, "secs": float(sim.get("secs", 0.0) or 0.0)}
                for i in range(2)
            ]
        else:
            teams = sim.get("teams") or []
            raw_scores = [float(teams[i].get("score", 0.0)) if i < len(teams) else 0.0 for i in range(self.n)]
            scores = [round(100.0 * s / 6.0, 4) for s in raw_scores]
            ranks = [int(teams[i].get("rank", self.n)) if i < len(teams) else self.n for i in range(self.n)]
            best_r = min(ranks) if ranks else 1
            winners = [i for i, r in enumerate(ranks) if r == best_r]
            stats = [
                {
                    "seat": i,
                    "melee_raw": round(raw_scores[i], 4),
                    "kill_pts": float(teams[i].get("kill_pts", 0.0)) if i < len(teams) else 0.0,
                    "first_place": 1 if ranks[i] == 1 else 0,
                }
                for i in range(self.n)
            ]

        return {
            "winner_seats": winners,
            "winner_team": None,
            "ranks": ranks,
            "scores": scores,
            "stats": stats,
            "events": [],
            "duration_steps": int(sim.get("steps", 1) or 1),
            "summary": f"{self.mode_key}/{self.map_name}: reason={sim.get('reason')} secs={sim.get('secs')} scores={scores} digest={sim.get('digest','')}",
            "replay_doc": {
                "protocol": "custom-html-v1",
                "viewer_template": "viewer/index.html",
                "payload": {
                    "replay_gz_b64": gz_b64,
                },
            },
        }
