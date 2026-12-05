import os
import textwrap
import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts.models import APIKey
from apps.arenas.agent_views import EXAMPLE_MINIMAL_REFEREE
from apps.matches.models import BenchmarkEntry, LeaderboardSnapshot, Match
from engine.builtin_arenas.boomerang.package import BOOMERANG_STARTER_BOT


@pytest.fixture
def seeded_env(db):
    call_command("seed_platform", skip_matches=True)
    from django.contrib.auth.models import User

    admin = User.objects.get(username="admin")
    alice = User.objects.get(username="alice")
    bob = User.objects.get(username="bob")
    _, admin_key = APIKey.issue(admin, "Test Admin Key", APIKey.KIND_AGENT, ["agent", "admin"])
    _, alice_key = APIKey.issue(alice, "Test Alice Key", APIKey.KIND_AGENT, ["agent"])
    _, bob_key = APIKey.issue(bob, "Test Bob Key", APIKey.KIND_AGENT, ["agent"])
    return {
        "admin": admin,
        "alice": alice,
        "bob": bob,
        "admin_key": admin_key,
        "alice_key": alice_key,
        "bob_key": bob_key,
    }


def _client(key=None):
    c = APIClient()
    if key:
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
    return c


def test_progressive_disclosure_and_custom_voxel_and_privacy(seeded_env):
    c_alice = _client(seeded_env["alice_key"])
    c_bob = _client(seeded_env["bob_key"])

    # 1. Progressive guide
    r = c_alice.get("/api/v1/agent/guide")
    assert r.status_code == 200
    assert any(a["slug"] == "boomerang" for a in r.data["published_arenas"])
    assert "admin_endpoints" not in r.data  # non-admin doesn't see admin endpoints

    # 2. Voxel spec & custom AI voxel upload
    spec = c_alice.get("/api/v1/agent/voxel-spec").data
    r_vox = c_alice.post("/api/v1/voxels", spec["minimal_example"], format="json")
    assert r_vox.status_code == 201
    custom_slug = r_vox.data["voxel"]["slug"]

    # Reject invalid voxel (missing head)
    r_bad = c_alice.post(
        "/api/v1/voxels",
        {"name": "Broken", "voxel_data": {"parts": {"body": {"voxels": [[0, 0, 0, "#FFFFFF"]]}}}},
        format="json",
    )
    assert r_bad.status_code == 400

    # 3. Create character with hidden model
    r_ch = c_alice.post(
        "/api/v1/characters",
        {
            "name": "SecretNinja",
            "voxel_slug": custom_slug,
            "is_model_public": False,
            "model_name": "TopSecret-Model-9",
            "harness_name": "SecretHarness",
        },
        format="json",
    )
    assert r_ch.status_code == 201
    ch_slug = r_ch.data["character"]["slug"]
    assert r_ch.data["character"]["model_name"] == "TopSecret-Model-9"  # Owner sees own model

    # Another player sees Hidden
    r_view = c_bob.get(f"/api/v1/characters/{ch_slug}")
    assert r_view.status_code == 200
    assert r_view.data["character"]["model_name"] == "Hidden"
    assert r_view.data["character"]["harness_name"] == "Hidden"


def test_sandbox_security_blocks_unsafe_bot(seeded_env):
    c_alice = _client(seeded_env["alice_key"])
    r_dry = c_alice.post(
        "/api/v1/arenas/boomerang/dry-run",
        {"code": "import os\nprint(os.listdir('.'))\n"},
        format="json",
    )
    assert r_dry.status_code == 400
    assert r_dry.data["passed"] is False


def test_anchored_player_eval_reference_lines_version_overwrite_and_admin_benchmark_lifecycle(seeded_env):
    c_admin = _client(seeded_env["admin_key"])
    c_alice = _client(seeded_env["alice_key"])

    # 1. Admin submits 2 benchmark entries (collection-only until Unified Tournament!)
    b1 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {
            "label": "ModelA + HarnessA",
            "model_name": "ModelA",
            "harness_name": "HarnessA",
            "voxel_slug": "gemini",
            "code": BOOMERANG_STARTER_BOT,
        },
        format="json",
    )
    assert b1.status_code == 201
    b1_id = b1.data["entry"]["id"]

    b2 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {
            "label": "ModelB + HarnessB",
            "model_name": "ModelB",
            "harness_name": "HarnessB",
            "voxel_slug": "sol",
            "code": BOOMERANG_STARTER_BOT,
        },
        format="json",
    )
    assert b2.status_code == 201
    b2_id = b2.data["entry"]["id"]
    assert b2.data["entry"]["suite_progress"]["status"] == "ready_for_tournament"

    # Inspect universal tournament schema & live planner before running!
    r_schema = c_admin.get("/api/v1/admin/arenas/boomerang/benchmarks/tournament-schema")
    assert r_schema.status_code == 200
    duel_schema = next(m for m in r_schema.data["schema"]["modes"] if m["key"] == "duel")
    assert len(duel_schema["scenarios"]) == 6

    # Plan custom selection: 2 selected maps, 2 seeds, swap_seats=True -> 1 pair x 2 maps x 2 seeds x 2 = 8 matches
    r_plan = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks/plan",
        {
            "mode_configs": {
                "duel": {"enabled": True, "scenarios": ["twinlakes", "stonecircle"], "seeds": [101, 202], "swap_seats": True},
                "ffa4": {"enabled": False},
            },
            "workers": 2,
        },
        format="json",
    )
    assert r_plan.status_code == 200
    assert r_plan.data["total_matches"] == 8

    # Admin runs Unified Full-Roster Tournament with selected maps (including hidden map stonecircle!)
    r_tour = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks/run-tournament",
        {
            "sync": True,
            "mode_configs": {
                "duel": {"enabled": True, "scenarios": ["twinlakes", "stonecircle"], "seeds": [101, 202], "swap_seats": True},
                "ffa4": {"enabled": False},
            },
            "workers": 2,
        },
        format="json",
    )
    assert r_tour.status_code == 200
    assert r_tour.data["completed"] == 8

    # 2. Player creates character, submits v1, previews & runs Anchor Evaluation against Admin Benchmarks!
    ch_a = c_alice.post("/api/v1/characters", {"name": "AliceBot", "voxel_slug": "deepseek"}, format="json").data["character"]["slug"]
    r_sub1 = c_alice.post("/api/v1/arenas/boomerang/submissions", {"character_slug": ch_a, "code": BOOMERANG_STARTER_BOT}, format="json")
    assert r_sub1.status_code == 201

    r_eval_plan = c_alice.post("/api/v1/arenas/boomerang/player-eval/plan", {"character_slug": ch_a}, format="json")
    assert r_eval_plan.status_code == 200
    assert r_eval_plan.data["anchor_count"] == 2
    assert r_eval_plan.data["total_matches"] == 8  # 2 anchors x 2 maps x 2 sides (ffa4 skipped since <3 anchors)
    assert "ffa4" in r_eval_plan.data["skipped_modes"]

    r_eval = c_alice.post("/api/v1/arenas/boomerang/player-eval", {"character_slug": ch_a, "sync": True}, format="json")
    assert r_eval.status_code == 200
    assert r_eval.data["run"]["status"] == "completed"
    assert r_eval.data["run"]["completed_matches"] == 8
    eval_run_id = r_eval.data["run"]["id"]
    assert c_alice.get(f"/api/v1/player-eval-runs/{eval_run_id}").data["run"]["progress_pct"] == 100.0

    # Player Leaderboard shows PLAYERS ONLY, with full K+1 shadow_standings vs b1/b2 attached!
    lb_p = c_alice.get("/api/v1/arenas/boomerang/leaderboard?track=player&mode=duel").data
    assert lb_p["match_count"] == 8
    assert lb_p["leaderboard_schema"]["extra_columns"][0]["key"] == "kills"
    assert all(not e["is_reference"] for e in lb_p["entries"])
    assert len(lb_p["entries"]) == 1 and lb_p["entries"][0]["name"] == "AliceBot" and lb_p["entries"][0]["matches"] == 8
    shadow = lb_p["entries"][0]["shadow_standings"]
    assert len(shadow) == 3  # AliceBot + 2 official benchmarks (K+1)
    assert any(s["is_player"] and s["name"] == "AliceBot" for s in shadow)
    assert sum(1 for s in shadow if not s["is_player"]) == 2
    assert lb_p["entries"][0]["shadow_total"] == 3

    # Verify a replay from Player Evaluation works cleanly
    pl_matches = c_alice.get(f"/api/v1/matches?arena=boomerang&track=player_ranked&characters={ch_a}&benchmark_entries={b1_id}").data
    assert pl_matches["total"] == 4
    r_rep = c_alice.get(f"/api/v1/matches/{pl_matches['matches'][0]['id']}/replay")
    assert r_rep.status_code == 200
    assert r_rep.data["replay"]["protocol"] == "voxel-scene-v1"
    assert "deepseek" in r_rep.data["voxel_models"]

    # Re-running evaluation atomically OVERWRITES old matches (still 8, not 16!)
    r_eval2 = c_alice.post("/api/v1/arenas/boomerang/player-eval", {"character_slug": ch_a, "sync": True}, format="json")
    assert r_eval2.status_code == 200
    assert r_eval2.data["run"]["superseded_matches"] == 8
    lb_p2 = c_alice.get("/api/v1/arenas/boomerang/leaderboard?track=player&mode=duel").data
    assert lb_p2["match_count"] == 8

    # Submitting v2 IMMEDIATELY clears v1's score (latest-submission-only guarantee!)
    r_sub2 = c_alice.post(
        "/api/v1/arenas/boomerang/submissions",
        {"character_slug": ch_a, "code": BOOMERANG_STARTER_BOT + "\n# v2\n", "notes": "v2"},
        format="json",
    )
    assert r_sub2.status_code == 201
    assert r_sub2.data["cleared_previous_matches"] == 8
    lb_p_after_v2 = c_alice.get("/api/v1/arenas/boomerang/leaderboard?track=player&mode=duel").data
    alice_after_v2 = next(e for e in lb_p_after_v2["entries"] if not e["is_reference"] and e["slug"] == ch_a)
    assert alice_after_v2["matches"] == 0
    assert alice_after_v2["submission_version"] == 2

    # Re-evaluating v2 puts v2 back on the leaderboard
    assert c_alice.post("/api/v1/arenas/boomerang/player-eval", {"character_slug": ch_a, "sync": True}, format="json").status_code == 200

    # Test combo replay lookup filtering by BOTH benchmark entries + map!
    r_combo = c_admin.get(f"/api/v1/matches?arena=boomerang&benchmark_entries={b1_id},{b2_id}&map=stonecircle")
    assert r_combo.status_code == 200
    assert r_combo.data["total"] == 4

    # Adding a 3rd model and re-running Unified Tournament cleanly supersedes old matches and runs all 3 pairs!
    b3 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {
            "label": "ModelC + HarnessC",
            "model_name": "ModelC",
            "harness_name": "HarnessC",
            "voxel_slug": "opus",
            "code": BOOMERANG_STARTER_BOT,
        },
        format="json",
    )
    assert b3.status_code == 201
    r_tour2 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks/run-tournament",
        {
            "sync": True,
            "mode_configs": {
                "duel": {"enabled": True, "scenarios": ["twinlakes", "yinyang"], "seeds": [101, 202], "swap_seats": True},
                "ffa4": {"enabled": False},
            },
            "workers": 2,
        },
        format="json",
    )
    assert r_tour2.status_code == 200
    assert r_tour2.data["superseded_matches"] == 8
    assert r_tour2.data["completed"] == 24  # C(3,2)=3 pairs x 8 matches

    # Player single-match practice vs official -> saved replay, ZERO impact on Player OR Admin leaderboards!
    r_chal = c_alice.post(
        "/api/v1/arenas/boomerang/matches/challenge-benchmark",
        {"character_slug": ch_a, "benchmark_entry_id": b1_id, "mode_key": "duel"},
        format="json",
    )
    assert r_chal.status_code == 201
    assert r_chal.data["ranked"] is False

    lb_player_after = c_alice.get("/api/v1/arenas/boomerang/leaderboard?track=player&mode=duel").data
    assert lb_player_after["match_count"] == 8  # unchanged!
    lb_admin_before_del = c_admin.get("/api/v1/arenas/boomerang/leaderboard?track=admin&mode=duel").data
    assert lb_admin_before_del["match_count"] == 24

    # Deleting Alice's character IMMEDIATELY removes it from the Player Leaderboard!
    assert c_alice.delete(f"/api/v1/characters/{ch_a}").status_code == 200
    lb_player_after_char_del = c_alice.get("/api/v1/arenas/boomerang/leaderboard?track=player&mode=duel").data
    assert lb_player_after_char_del["entries"] == []

    # Admin deletes b2 to rerun -> matches involving b2 (16 matches) excluded, b1 vs b3 (8 matches) remain intact!
    r_del = c_admin.delete(f"/api/v1/admin/benchmarks/{b2_id}", {"reason": "Prompt bug rerun"}, format="json")
    assert r_del.status_code == 200
    assert r_del.data["excluded_matches"] == 16

    lb_admin_after_del = c_admin.get("/api/v1/arenas/boomerang/leaderboard?track=admin&mode=duel").data
    assert lb_admin_after_del["match_count"] == 8
    assert len(lb_admin_after_del["entries"]) == 2  # b1 and b3 remain


def test_admin_ai_creates_validates_and_publishes_brand_new_arena(seeded_env):
    c_admin = _client(seeded_env["admin_key"])

    # 1. Admin AI reads authoring spec
    r_spec = c_admin.get("/api/v1/admin/arena-authoring-spec")
    assert r_spec.status_code == 200
    assert "minimal_referee_example" in r_spec.data

    koth_bot = textwrap.dedent(
        """
        import sys
        hdr = sys.stdin.readline().split()
        seat = int(hdr[1])
        while True:
            ln = sys.stdin.readline()
            if not ln:
                break
            vals = ln.split()
            x = float(vals[1 + seat * 2])
            z = float(vals[2 + seat * 2])
            print(f"{-x:.2f} {-z:.2f}", flush=True)
        """
    ).strip()

    # 2. Create draft arena
    r_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "king-of-hill",
            "name": "山丘之王",
            "summary": "抢占场地中央高地得分的通用体素竞技场",
            "category": "strategy",
            "manifest": {
                "interaction_model": "realtime_tick",
                "submission_format": "python_single_file",
                "limits": {"max_code_bytes": 32768, "step_timeout_ms": 150, "first_step_timeout_ms": 1000, "max_steps": 80},
                "modes": [{"key": "duel", "label": "1v1", "player_count": 2, "rating_engine": "elo", "maps": ["center"]}],
                "benchmark_policy": {"stochasticity": "low", "modes": {"duel": {"pairing": "round_robin_swap_seats", "maps": ["center"], "seeds": [1]}}},
            },
            "brief_md": "# 山丘之王\n向原点 (0,0) 移动。",
            "starter_code": koth_bot,
            "referee_code": EXAMPLE_MINIMAL_REFEREE,
            "smoke_bots": {"bot_a": koth_bot, "bot_b": koth_bot},
        },
        format="json",
    )
    assert r_draft.status_code == 201
    ver_id = r_draft.data["version"]["id"]

    # Cannot publish before validation!
    assert c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/publish").status_code == 400

    # 3. Validate draft (AST + determinism + smoke run + voxel-scene-v1 schema)
    r_val = c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/validate")
    assert r_val.status_code == 200
    assert r_val.data["passed"] is True

    # 4. Preview 3D replay before publishing
    r_prev = c_admin.get(f"/api/v1/admin/arenas/drafts/{ver_id}/preview-replay")
    assert r_prev.status_code == 200
    assert r_prev.data["replay"]["protocol"] == "voxel-scene-v1"

    # 5. Human admin publishes it live
    r_pub = c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/publish")
    assert r_pub.status_code == 200
    assert r_pub.data["published"] is True

    # 6. Now visible in public arenas list!
    r_list = c_admin.get("/api/v1/arenas")
    assert any(a["slug"] == "king-of-hill" for a in r_list.data["arenas"])


def test_benchmark_ticket_least_privilege_and_delete_rerun_slot_and_voxel_delete(seeded_env):
    c_admin = _client(seeded_env["admin_key"])
    c_alice = _client(seeded_env["alice_key"])

    # 1. Custom voxel create, inspect, and delete
    spec = c_alice.get("/api/v1/agent/voxel-spec").data
    rv = c_alice.post("/api/v1/voxels", spec["minimal_example"], format="json")
    assert rv.status_code == 201
    vslug = rv.data["voxel"]["slug"]
    assert c_alice.get(f"/api/v1/voxels/{vslug}").status_code == 200
    assert c_alice.delete(f"/api/v1/voxels/{vslug}").status_code == 200
    assert c_alice.get(f"/api/v1/voxels/{vslug}").status_code == 404

    # 2. Admin pre-creates a Benchmark Slot locked to "Gemini Argon + Antigravity"
    r_slot = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmark-slots",
        {
            "model_name": "Gemini Argon",
            "harness_name": "Antigravity",
            "voxel_slug": "gemini",
            "prompt_version": "std-v1",
        },
        format="json",
    )
    assert r_slot.status_code == 201
    slot_id = r_slot.data["entry"]["id"]
    ticket = r_slot.data["ticket_token"]
    assert ticket.startswith("vaa_bt_")
    assert "Authorization: Bearer " + ticket in r_slot.data["prompt"]

    # 3. Tested AI uses ONLY the ticket token (cannot access admin endpoints!)
    c_ai = _client(ticket)
    assert c_ai.get("/api/v1/admin/arenas/drafts").status_code in (401, 403)
    assert c_ai.delete(f"/api/v1/admin/benchmarks/{slot_id}").status_code in (401, 403)

    # Ticket holder CAN inspect /agent/guide, /benchmark-ticket, and /dry-run
    assert c_ai.get("/api/v1/agent/guide").data["mode"] == "admin_benchmark_ticket"
    t_info = c_ai.get("/api/v1/benchmark-ticket")
    assert t_info.status_code == 200
    assert t_info.data["arena"]["slug"] == "boomerang"

    r_dry = c_ai.post("/api/v1/benchmark-ticket/dry-run", {"code": BOOMERANG_STARTER_BOT}, format="json")
    assert r_dry.status_code == 200
    assert r_dry.data["passed"] is True

    # Failed submission keeps ticket active!
    r_bad = c_ai.post("/api/v1/benchmark-ticket/submit", {"code": "import os\n"}, format="json")
    assert r_bad.status_code == 400
    assert c_ai.get("/api/v1/benchmark-ticket").status_code == 200

    # Valid submission consumes ticket & locks model_name from admin slot!
    r_sub = c_ai.post("/api/v1/benchmark-ticket/submit", {"code": BOOMERANG_STARTER_BOT}, format="json")
    assert r_sub.status_code == 201
    assert r_sub.data["ticket_consumed"] is True
    assert r_sub.data["entry"]["model_name"] == "Gemini Argon"

    # Reusing consumed ticket is rejected!
    assert c_ai.post("/api/v1/benchmark-ticket/submit", {"code": BOOMERANG_STARTER_BOT}, format="json").status_code == 401

    # 4. One-click Delete & Generate Rerun Slot!
    r_rerun = c_admin.post(f"/api/v1/admin/benchmarks/{slot_id}/delete-and-rerun-slot", {"reason": "Retry"}, format="json")
    assert r_rerun.status_code == 201
    assert r_rerun.data["entry"]["rerun_of_id"] == slot_id
    assert r_rerun.data["entry"]["model_name"] == "Gemini Argon"
    assert r_rerun.data["ticket_token"].startswith("vaa_bt_")

    # 5. Admin edits arena rules prompt (brief_md) and non-admin is blocked
    arena_detail = c_admin.get("/api/v1/arenas/boomerang").data["arena"]
    ver_id = arena_detail["version_id"]
    assert c_alice.patch(f"/api/v1/admin/arenas/versions/{ver_id}/prompt", {"brief_md": "hacked"}, format="json").status_code == 403
    r_edit = c_admin.patch(
        f"/api/v1/admin/arenas/versions/{ver_id}/prompt",
        {"brief_md": "# 回旋镖大作战（修订版）\n新增补充说明。", "summary": "修订简介"},
        format="json",
    )
    assert r_edit.status_code == 200
    assert "修订版" in c_alice.get("/api/v1/arenas/boomerang/brief").data["brief_md"]
    # Invalid starter_code is rejected
    assert c_admin.patch(f"/api/v1/admin/arenas/versions/{ver_id}/prompt", {"starter_code": "import os\n"}, format="json").status_code == 400


def test_avatarless_sideview_bridge_arena_full_lifecycle(seeded_env):
    """Verify an Admin AI can author, validate, preview, publish, and benchmark an avatarless
    side-view physics/engineering arena (Bridge Builder style) with custom_blocks, beams, and primitive props.
    """
    c_admin = _client(seeded_env["admin_key"])

    bridge_referee = textwrap.dedent(
        '''
        import json
        import math

        class ArenaReferee:
            """Minimal Bridge Builder physics demo using voxel-scene-v1 beams + custom_blocks + side camera."""
            def setup(self, mode_key, map_name, seed, participants):
                self.map_name = map_name
                self.span = 12.0 if map_name == "canyon_12m" else 8.0
                self.t = 0
                self.max_t = 24
                self.score = 0.0
                self.beams_cfg = []
                self.nodes_cfg = []
                return {
                    "headers": [""],
                    "world": {
                        "width": self.span + 8.0,
                        "depth": 6.0,
                        "height": 8.0,
                        "default_camera": "side",
                        "sky_color": "#DCEEFB",
                        "pit_color": "#3B82A6",
                        "custom_blocks": [
                            {"x": 2.0, "y": 1.5, "z": 3.0, "w": 4.0, "h": 3.0, "d": 4.0, "color": "#7A6A53"},
                            {"x": self.span + 6.0, "y": 1.5, "z": 3.0, "w": 4.0, "h": 3.0, "d": 4.0, "color": "#7A6A53"},
                        ],
                    },
                    "actors_meta": [],
                    "prop_defs": {
                        "truck_body": {"kind": "box", "size": [1.8, 0.8, 1.0], "color": "#0F62FE"},
                        "wheel": {"kind": "cylinder", "radius": 0.3, "height": 1.1, "axis": "z", "color": "#181818"},
                    },
                    "tick_rate": 20,
                    "theme": "engineering",
                }

            def observe(self, seat):
                return ""

            def step(self, raw_actions):
                if self.t == 0:
                    cfg = json.loads(raw_actions[0] or "{}")
                    self.nodes_cfg = cfg.get("nodes", [])
                    self.beams_cfg = cfg.get("beams", [])
                    cost = 0.0
                    for a, b in self.beams_cfg:
                        na, nb = self.nodes_cfg[a], self.nodes_cfg[b]
                        cost += math.hypot(nb[0] - na[0], nb[1] - na[1]) * 100.0
                    # Score is bridge cost in dollars (lower is better!)
                    self.score = round(cost, 2) if self.beams_cfg else 99999.0

                self.t += 1
                prog = self.t / float(self.max_t)
                truck_x = 2.0 + prog * (self.span + 4.0)
                beams_frame = []
                for idx, (a, b) in enumerate(self.beams_cfg):
                    na, nb = self.nodes_cfg[a], self.nodes_cfg[b]
                    mid_x = 0.5 * (na[0] + nb[0])
                    stress = max(0.05, min(0.95, 1.0 - abs(truck_x - mid_x) / 6.0))
                    beams_frame.append({
                        "id": f"b{idx}",
                        "p0": [na[0], na[1], 3.0],
                        "p1": [nb[0], nb[1], 3.0],
                        "radius": 0.08,
                        "stress": round(stress, 3),
                    })
                frame = {
                    "t": self.t,
                    "actors": [],
                    "beams": beams_frame,
                    "props": [
                        {"id": "truck", "def": "truck_body", "x": round(truck_x, 2), "y": 3.55, "z": 3.0, "rz": 0.0},
                        {"id": "w_l", "def": "wheel", "x": round(truck_x - 0.55, 2), "y": 3.2, "z": 3.0, "rz": round(-prog * 12.0, 2)},
                        {"id": "w_r", "def": "wheel", "x": round(truck_x + 0.55, 2), "y": 3.2, "z": 3.0, "rz": round(-prog * 12.0, 2)},
                    ],
                    "fx": [],
                    "hud": {"score": self.score, "status": f"载荷进度 {int(prog * 100)}%"},
                }
                return self.t >= self.max_t, frame

            def result(self):
                return {
                    "winner_seats": [0] if self.score > 0 else [],
                    "winner_team": None,
                    "ranks": [1],
                    "scores": [self.score],
                    "stats": [{"seat": 0, "beams": len(self.beams_cfg)}],
                    "events": [],
                    "duration_steps": self.t,
                    "summary": f"桥梁得分 {self.score}",
                }
        '''
    ).strip()

    bridge_json = '{"nodes": [[4.0, 3.0], [8.0, 3.0], [12.0, 3.0], [8.0, 5.2]], "beams": [[0, 1], [1, 2], [0, 3], [1, 3], [2, 3]]}'

    r_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "bridge-builder",
            "name": "造桥大赛",
            "summary": "无体素角色、侧视物理桁架受力评测赛场",
            "category": "engineering",
            "manifest": {
                "interaction_model": "single_shot",
                "submission_format": "json_config",
                "avatar_mode": "none",
                "limits": {"max_code_bytes": 32768, "max_steps": 60},
                "modes": [
                    {
                        "key": "standard",
                        "label": "最低造价",
                        "player_count": 1,
                        "rating_engine": "numeric_score_mean",
                        "higher_is_better": False,
                        "scenario_label": "桥梁关卡",
                        "scenarios": [
                            {"key": "canyon_8m", "label": "8米峡谷", "group": "public"},
                            {"key": "canyon_12m", "label": "12米深谷", "group": "hidden"},
                        ],
                        "leaderboard_schema": {
                            "primary_label": "平均造价",
                            "primary_unit": "$",
                            "decimals": 1,
                            "extra_columns": [
                                {"key": "beams", "label": "杆件数", "agg": "mean", "unit": "", "decimals": 0},
                            ],
                        },
                    }
                ],
                "benchmark_policy": {
                    "stochasticity": "none",
                    "modes": {
                        "standard": {"pairing": "solo_suite", "scenarios": ["canyon_8m", "canyon_12m"], "seeds": [0]}
                    },
                },
            },
            "brief_md": "# 造桥大赛\n提交节点与桁架 JSON，在卡车通过时保持受力低于阈值并尽量降低造价。",
            "starter_code": bridge_json,
            "referee_code": bridge_referee,
            "smoke_bots": {"truss_starter": bridge_json},
        },
        format="json",
    )
    assert r_draft.status_code == 201
    ver_id = r_draft.data["version"]["id"]

    # Validate gate passes with empty actors_meta, side camera, custom_blocks, and stress beams!
    r_val = c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/validate")
    assert r_val.status_code == 200, r_val.data
    assert r_val.data["passed"] is True

    # Preview replay returns empty actors_meta, side camera, and frame beams
    r_prev = c_admin.get(f"/api/v1/admin/arenas/drafts/{ver_id}/preview-replay")
    assert r_prev.status_code == 200
    assert r_prev.data["replay"]["actors_meta"] == []
    assert r_prev.data["replay"]["world"]["default_camera"] == "side"
    assert len(r_prev.data["replay"]["frames"][0]["beams"]) == 5

    # Publish and run unified solo tournament across both levels!
    assert c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/publish").status_code == 200
    r_b = c_admin.post(
        "/api/v1/admin/arenas/bridge-builder/benchmarks",
        {
            "label": "EngineerBot + Codex",
            "model_name": "EngineerBot",
            "harness_name": "Codex",
            "voxel_slug": "deepseek",
            "code": bridge_json,
        },
        format="json",
    )
    assert r_b.status_code == 201
    r_tour = c_admin.post(
        "/api/v1/admin/arenas/bridge-builder/benchmarks/run-tournament",
        {"sync": True},
        format="json",
    )
    assert r_tour.status_code == 200
    assert r_tour.data["completed"] == 2  # 1 model x 2 bridge levels
    lb = c_admin.get("/api/v1/arenas/bridge-builder/leaderboard?track=admin&mode=standard").data
    assert lb["match_count"] == 2
    assert lb["leaderboard_schema"]["primary_label"] == "平均造价"
    assert lb["leaderboard_schema"]["higher_is_better"] is False
    assert lb["leaderboard_schema"]["show_win_rate"] is False
    assert lb["entries"][0]["extra_metrics"]["beams"] == 5

    # Now a player submits a CHEAPER bridge (fewer beams) and runs Solo Player Evaluation!
    c_alice = _client(seeded_env["alice_key"])
    ch_bridge = c_alice.post("/api/v1/characters", {"name": "CheaperBridge", "voxel_slug": "deepseek"}, format="json").data["character"]["slug"]
    cheaper_json = '{"nodes": [[4.0, 3.0], [8.0, 3.0], [12.0, 3.0]], "beams": [[0, 1], [1, 2]]}'
    assert c_alice.post("/api/v1/arenas/bridge-builder/submissions", {"character_slug": ch_bridge, "code": cheaper_json}, format="json").status_code == 201
    r_pe = c_alice.post("/api/v1/arenas/bridge-builder/player-eval", {"character_slug": ch_bridge, "sync": True}, format="json")
    assert r_pe.status_code == 200
    assert r_pe.data["run"]["completed_matches"] == 2  # Both bridge levels!

    # Player Leaderboard lists ONLY players, while shadow_standings shows CheaperBridge #1 above Admin Benchmark (#2)!
    lb_p = c_alice.get("/api/v1/arenas/bridge-builder/leaderboard?track=player&mode=standard").data
    assert len(lb_p["entries"]) == 1
    assert lb_p["entries"][0]["name"] == "CheaperBridge"
    assert lb_p["entries"][0]["is_reference"] is False
    assert lb_p["entries"][0]["extra_metrics"]["beams"] == 2
    assert lb_p["entries"][0]["shadow_rank"] == 1
    assert lb_p["entries"][0]["officials_beaten"] == 1
    sh = lb_p["entries"][0]["shadow_standings"]
    assert len(sh) == 2
    assert sh[0]["is_player"] is True and sh[0]["name"] == "CheaperBridge"
    assert sh[1]["is_player"] is False
    assert sh[0]["rating"] < sh[1]["rating"]


def test_polyglot_cpp_vs_python_bot_and_cpp_security(seeded_env):
    """Verify compiled C++17 bots compete directly against Python bots in Boomerang Brawl,
    while unsafe C++ syscalls/headers are blocked by static audit.
    """
    c_admin = _client(seeded_env["admin_key"])
    c_alice = _client(seeded_env["alice_key"])

    # 1. Unsafe C++ code (system() / socket header) is rejected
    r_bad = c_alice.post(
        "/api/v1/arenas/boomerang/dry-run",
        {"language": "cpp", "code": "#include <cstdlib>\nint main(){ system(\"echo pwn\"); return 0; }\n"},
        format="json",
    )
    assert r_bad.status_code == 400
    assert r_bad.data["passed"] is False

    # 2. Valid C++17 Boomerang bot compiles, caches, passes dry-run, submits, and battles a Python benchmark!
    cpp_boomerang_bot = textwrap.dedent(
        r"""
        #include <iostream>
        #include <string>
        #include <sstream>
        int main() {
            std::ios::sync_with_stdio(false);
            std::cin.tie(nullptr);
            std::string line;
            int n = 2, h = 0;
            while (std::getline(std::cin, line)) {
                if (line.empty()) continue;
                std::istringstream iss(line);
                std::string tok;
                iss >> tok;
                if (tok == "SEAT") { int seat; iss >> seat >> n; }
                else if (tok == "MAP") { int w; iss >> w >> h; for (int i = 0; i < h; ++i) std::getline(std::cin, line); }
                else if (tok == "WAVE") { for (int i = 0; i < h; ++i) std::getline(std::cin, line); }
                else if (tok == "SPAWN") { break; }
            }
            while (std::getline(std::cin, line)) {
                if (line.empty()) continue;
                for (int i = 0; i < 2 * n; ++i) {
                    if (!std::getline(std::cin, line)) return 0;
                }
                std::cout << "1000 0 1 1000 0 0\n" << std::flush;
            }
            return 0;
        }
        """
    ).strip()

    r_dry = c_alice.post("/api/v1/arenas/boomerang/dry-run", {"language": "cpp", "code": cpp_boomerang_bot}, format="json")
    assert r_dry.status_code == 200, r_dry.data
    assert r_dry.data["passed"] is True

    ch_cpp = c_alice.post("/api/v1/characters", {"name": "CppNinja", "voxel_slug": "grok"}, format="json").data["character"]["slug"]
    r_sub = c_alice.post(
        "/api/v1/arenas/boomerang/submissions",
        {"character_slug": ch_cpp, "language": "cpp", "code": cpp_boomerang_bot},
        format="json",
    )
    assert r_sub.status_code == 201
    assert r_sub.data["submission"]["language"] == "cpp"

    # Admin submits a Python benchmark entry; C++ player evaluates against Python benchmark!
    assert c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {"label": "PyAnchor + Harness", "model_name": "PyAnchor", "harness_name": "Harness", "voxel_slug": "deepseek", "code": BOOMERANG_STARTER_BOT},
        format="json",
    ).status_code == 201

    r_ev = c_alice.post("/api/v1/arenas/boomerang/player-eval", {"character_slug": ch_cpp, "sync": True}, format="json")
    assert r_ev.status_code == 200
    assert r_ev.data["run"]["status"] == "completed"
    assert r_ev.data["run"]["completed_matches"] == 4


def test_native_cpp_engine_file_bundle_metrics_report_geomean_and_12p_tile_updates(seeded_env):
    """Verify:
    1. Arena with native C++ simulation engine (`manifest.native_engine` + `package_files`),
       multi-file C++ `file_bundle` submissions (`ENGINE_API.compile_and_run_bundle`),
       `metrics-report-v1` replay, and `numeric_score_geomean` leaderboard (Warehouse/Optimization pattern).
    2. 12-player arena with `tile_updates` in `voxel-scene-v1` and `custom-html-v1` replay validation (Tron/Land pattern).
    """
    c_admin = _client(seeded_env["admin_key"])

    native_ref_cpp = textwrap.dedent(
        r"""
        #include <iostream>
        int main() {
            long long n;
            if (!(std::cin >> n)) return 1;
            std::cout << (n * (n + 1) / 2) << "\n";
            return 0;
        }
        """
    ).strip()

    opt_referee = textwrap.dedent(
        r'''
        class ArenaReferee:
            def setup(self, mode_key, map_name, seed, participants):
                self.workload = map_name
                self.n_val = 10000 if map_name == "load_a" else 20000
                self.score = 0.0
                self.cases = []
                return {"headers": [""], "world": {"width": 10.0, "depth": 10.0}, "actors_meta": []}

            def observe(self, seat):
                return ""

            def step(self, raw_actions):
                ref_out = ENGINE_API.run_native(f"{self.n_val}\n", timeout_sec=5.0)
                cand_out = ENGINE_API.compile_and_run_bundle(
                    raw_actions[0],
                    compile_sources=["src/main.cpp"],
                    stdin_text=f"{self.n_val}\n",
                    timeout_sec=5.0,
                )
                passed = bool(ref_out["ok"] and cand_out["ok"] and ref_out["stdout"].strip() == cand_out["stdout"].strip())
                # Deterministic speedup proxy for test stability (real warehouse uses baseline_ms / elapsed_ms)
                speedup = 4.0 if self.workload == "load_a" else 9.0
                self.score = speedup if passed else 0.0
                self.cases.append({
                    "name": self.workload,
                    "passed": passed,
                    "baseline_ms": 40.0,
                    "elapsed_ms": cand_out.get("elapsed_ms", 0.0),
                    "speedup": speedup if passed else 0.0,
                    "score": self.score,
                    "detail": cand_out.get("compile_error") or ("输出逐字节一致" if passed else "输出不一致"),
                })
                return True, None

            def result(self):
                return {
                    "winner_seats": [0] if self.score > 0 else [],
                    "winner_team": None,
                    "ranks": [1],
                    "scores": [self.score],
                    "stats": [{"seat": 0, "passed_cases": 1 if self.score > 0 else 0}],
                    "events": [],
                    "duration_steps": 1,
                    "summary": f"加速比 {self.score}x",
                    "replay_doc": {
                        "protocol": "metrics-report-v1",
                        "cases": self.cases,
                        "summary_metrics": {"负载": self.workload, "加速比": f"{self.score}x"},
                    },
                }
        '''
    ).strip()

    bundle_starter = {
        "files": {
            "src/helper.hpp": "inline long long tri_sum(long long n){ return n * (n + 1) / 2; }\n",
            "src/main.cpp": '#include <iostream>\n#include "helper.hpp"\nint main(){ long long n; if(!(std::cin>>n)) return 1; std::cout << tri_sum(n) << "\\n"; return 0; }\n',
        }
    }

    r_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "warehouse-opt",
            "name": "仓储极速优化",
            "summary": "多文件 C++ 工程包 + 原生 C++ 基线对拍 + 几何平均加速比榜",
            "category": "optimization",
            "manifest": {
                "interaction_model": "benchmark_suite",
                "submission_format": "file_bundle",
                "avatar_mode": "none",
                "bundle_schema": {"required_files": ["src/main.cpp"]},
                "native_engine": {"sources": ["engine/ref_calc.cpp"], "std": "c++17", "opt": "-O2", "output_name": "ref_calc.bin"},
                "limits": {"max_code_bytes": 262144, "max_steps": 1},
                "modes": [
                    {
                        "key": "speedup",
                        "label": "加速比评测",
                        "player_count": 1,
                        "rating_engine": "numeric_score_geomean",
                        "scenario_label": "隐藏负载",
                        "scenarios": [
                            {"key": "load_a", "label": "负载 A", "group": "public"},
                            {"key": "load_b", "label": "负载 B", "group": "hidden"},
                        ],
                        "leaderboard_schema": {
                            "primary_label": "几何平均加速比",
                            "primary_unit": "×",
                            "decimals": 2,
                            "extra_columns": [{"key": "passed_cases", "label": "通过负载", "agg": "sum", "decimals": 0}],
                        },
                    }
                ],
                "benchmark_policy": {
                    "stochasticity": "none",
                    "modes": {"speedup": {"pairing": "solo_suite", "scenarios": ["load_a", "load_b"], "seeds": [0]}},
                },
            },
            "brief_md": "# 仓储极速优化\n提交多文件 C++ 工程包。",
            "starter_code": bundle_starter,
            "referee_code": opt_referee,
            "package_files": {"engine/ref_calc.cpp": native_ref_cpp},
            "smoke_bots": {"bundle_starter": bundle_starter},
        },
        format="json",
    )
    assert r_draft.status_code == 201, r_draft.data
    ver_id = r_draft.data["version"]["id"]

    r_val = c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/validate")
    assert r_val.status_code == 200, r_val.data
    assert r_val.data["passed"] is True
    assert any(c["check"] == "native_engine_compile" and c["ok"] for c in r_val.data["report"]["checks"])

    r_prev = c_admin.get(f"/api/v1/admin/arenas/drafts/{ver_id}/preview-replay")
    assert r_prev.status_code == 200
    assert r_prev.data["replay"]["protocol"] == "metrics-report-v1"
    assert r_prev.data["replay"]["cases"][0]["passed"] is True

    assert c_admin.post(f"/api/v1/admin/arenas/drafts/{ver_id}/publish").status_code == 200
    assert c_admin.post(
        "/api/v1/admin/arenas/warehouse-opt/benchmarks",
        {"label": "OptModel + Codex", "model_name": "OptModel", "harness_name": "Codex", "voxel_slug": "sol", "files": bundle_starter["files"]},
        format="json",
    ).status_code == 201

    r_tour = c_admin.post("/api/v1/admin/arenas/warehouse-opt/benchmarks/run-tournament", {"sync": True}, format="json")
    assert r_tour.status_code == 200
    assert r_tour.data["completed"] == 2
    lb = c_admin.get("/api/v1/arenas/warehouse-opt/leaderboard?track=admin&mode=speedup").data
    # Geometric mean of 4.0 and 9.0 == 6.0!
    assert lb["entries"][0]["rating"] == 6.0
    assert lb["entries"][0]["extra_metrics"]["passed_cases"] == 2

    # Verify 12-player mode + tile_updates + custom-html-v1 protocol validators directly!
    from engine.arena_gate import validate_manifest
    from engine.replay_schema import validate_replay_document

    assert validate_manifest({
        "interaction_model": "realtime_tick",
        "submission_format": "polyglot_bot",
        "modes": [{"key": "melee12", "label": "12人光轮", "player_count": 12, "rating_engine": "bradley_terry_ffa"}],
    }) == []
    assert validate_replay_document({
        "protocol": "voxel-scene-v1",
        "arena_slug": "tron",
        "mode": "melee12",
        "world": {"width": 20.0, "depth": 20.0},
        "actors_meta": [],
        "frames": [{"t": 0, "actors": [], "tile_updates": [[3, 4, "#0F62FE", 0.5], [5, 6, "#E11D48", 0.5]]}],
        "result": {"ranks": [1], "scores": [10.0]},
    }) == []
    assert validate_replay_document({
        "protocol": "custom-html-v1",
        "arena_slug": "custom-canvas",
        "mode": "duel",
        "html": "<!doctype html><html><head></head><body><canvas id='c'></canvas></body></html>",
        "payload": {"ticks": [1, 2, 3]},
        "result": {"ranks": [1, 2], "scores": [10, 5]},
    }) == []


def test_pluggable_viewer_templates_output_files_extra_flags_and_edge_cases(seeded_env):
    """Verify:
    1. Unknown /api/* returns clean JSON 404 (not HTML).
    2. Invalid smoke_bots type (list instead of dict) returns 400 JSON.
    3. Native C++ engine supports whitelisted extra_flags (-ffp-contract=off) and output_files capture.
    4. Pluggable viewer_templates (with query string) pass gate, serve via /api/v1/arenas/versions/<id>/assets/...,
       and /runtime/three/build/three.module.js serves 200 JS.
    5. Solo failed match (winner_seats=[]) records losses=1, draws=0 (not draw).
    """
    c_admin = _client(seeded_env["admin_key"])

    # 1. Clean JSON 404 on unknown /api/... route
    r_404 = c_admin.get("/api/v1/does-not-exist")
    assert r_404.status_code == 404
    assert "error" in r_404.json()

    # 2. Platform-hosted Three.js runtime serves JS module cleanly
    r_three = c_admin.get("/runtime/three/build/three.module.js")
    assert r_three.status_code == 200
    assert "javascript" in r_three["Content-Type"]

    # 3. smoke_bots as list rejected cleanly with 400 JSON
    r_bad_smoke = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "bad-smoke",
            "name": "Bad Smoke",
            "manifest": {"interaction_model": "single_shot", "submission_format": "json_config", "modes": [{"key": "m", "label": "M", "player_count": 1, "rating_engine": "numeric_score_mean"}]},
            "brief_md": "test",
            "starter_code": "{}",
            "referee_code": "class ArenaReferee:\n    pass\n",
            "smoke_bots": ["not_a_dict"],
        },
        format="json",
    )
    assert r_bad_smoke.status_code == 400
    assert "smoke_bots" in r_bad_smoke.data["error"]

    # 4. Native C++ engine with -ffp-contract=off + output_files + viewer_templates
    sim_cpp = textwrap.dedent(
        r"""
        #include <fstream>
        #include <iostream>
        int main(int argc, char** argv) {
            int val = 0;
            if (argc > 1) { std::ifstream fin(argv[1]); fin >> val; }
            if (argc > 2) {
                std::ofstream fout(argv[2]);
                fout << "FRAME 0 " << val << "\n";
                fout << "FRAME 1 " << (val * 2) << "\n";
            }
            std::cout << "OK " << val << "\n";
            return 0;
        }
        """
    ).strip()

    ref_code = textwrap.dedent(
        r'''
        import json

        class ArenaReferee:
            def setup(self, mode_key, map_name, seed, participants):
                self.map_name = map_name
                self.res = None
                return {"headers": [""], "world": {"width": 10.0, "depth": 10.0}, "actors_meta": []}

            def observe(self, seat):
                return ""

            def step(self, raw_actions):
                cfg = json.loads(raw_actions[0] or "{}")
                v = int(cfg.get("val", 0))
                out = ENGINE_API.run_native(
                    "",
                    args=["in.txt", "frames.txt"],
                    extra_files={"in.txt": f"{v}\n"},
                    output_files=["frames.txt"],
                    timeout_sec=5.0,
                )
                frames_txt = (out.get("output_files") or {}).get("frames.txt", "")
                passed = bool(out.get("ok") and v > 0 and "FRAME 1" in frames_txt)
                self.res = {
                    "winner_seats": [0] if passed else [],
                    "winner_team": None,
                    "ranks": [1],
                    "scores": [float(v) if passed else 0.0],
                    "stats": [{"seat": 0}],
                    "events": [{"t": 0, "text": f"v={v} passed={passed}"}],
                    "duration_steps": 2,
                    "summary": f"v={v}",
                    "replay_doc": {
                        "protocol": "custom-html-v1",
                        "viewer_templates": [
                            {"key": "3d", "label": "3D 视图", "path": "viewer/player3d.html?ss=1"},
                            {"key": "2d", "label": "2D 视图", "path": "viewer/player2d.html"},
                        ],
                        "payload": {"frames_txt": frames_txt, "val": v},
                        "events": [{"t": 0, "text": f"v={v}"}],
                    },
                }
                return True, None

            def result(self):
                return self.res
        '''
    ).strip()

    r_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "viewer-tpl-arena",
            "name": "高精视图测试场",
            "summary": "测试可插拔高精回放模板、output_files 与 solo 败场统计",
            "manifest": {
                "interaction_model": "single_shot",
                "submission_format": "json_config",
                "avatar_mode": "none",
                "native_engine": {
                    "sources": ["engine/sim.cpp"],
                    "std": "c++17",
                    "opt": "-O2",
                    "extra_flags": ["-ffp-contract=off"],
                    "output_name": "sim_bin",
                },
                "modes": [
                    {
                        "key": "solo",
                        "label": "单人",
                        "player_count": 1,
                        "rating_engine": "numeric_score_mean",
                        "scenarios": [{"key": "s1", "label": "关卡1"}],
                    }
                ],
                "benchmark_policy": {
                    "stochasticity": "none",
                    "modes": {"solo": {"pairing": "solo_suite", "scenarios": ["s1"], "seeds": [1]}},
                },
            },
            "brief_md": "# 测试",
            "starter_code": '{"val": 42}',
            "referee_code": ref_code,
            "package_files": {
                "engine/sim.cpp": sim_cpp,
                "viewer/player3d.html": "<!doctype html><html><body>3D</body></html>",
                "viewer/player2d.html": "<!doctype html><html><body>2D</body></html>",
            },
            "smoke_bots": {"ok_bot": '{"val": 42}'},
        },
        format="json",
    )
    assert r_draft.status_code == 201, r_draft.data
    vid = r_draft.data["version"]["id"]

    r_val = c_admin.post(f"/api/v1/admin/arenas/drafts/{vid}/validate")
    assert r_val.status_code == 200, r_val.data
    assert r_val.data["passed"] is True

    r_prev = c_admin.get(f"/api/v1/admin/arenas/drafts/{vid}/preview-replay")
    assert r_prev.status_code == 200
    assert r_prev.data["viewer_assets_base"] == f"/api/v1/arenas/versions/{vid}/assets/"
    assert "FRAME 1 84" in r_prev.data["replay"]["payload"]["frames_txt"]

    # Viewer asset endpoint serves HTML with SAMEORIGIN and blocks .cpp source download
    r_asset = c_admin.get(f"/api/v1/arenas/versions/{vid}/assets/viewer/player3d.html?ss=1")
    assert r_asset.status_code == 200
    assert r_asset["X-Frame-Options"] == "SAMEORIGIN"
    assert c_admin.get(f"/api/v1/arenas/versions/{vid}/assets/engine/sim.cpp").status_code == 403

    # Publish & submit a FAILING solo benchmark -> verify losses=1, draws=0!
    assert c_admin.post(f"/api/v1/admin/arenas/drafts/{vid}/publish").status_code == 200
    assert c_admin.post(
        "/api/v1/admin/arenas/viewer-tpl-arena/benchmarks",
        {"label": "FailBot + Codex", "model_name": "FailBot", "harness_name": "Codex", "voxel_slug": "deepseek", "code": '{"val": 0}'},
        format="json",
    ).status_code == 201
    r_tour = c_admin.post("/api/v1/admin/arenas/viewer-tpl-arena/benchmarks/run-tournament", {"sync": True}, format="json")
    assert r_tour.status_code == 200
    lb = c_admin.get("/api/v1/arenas/viewer-tpl-arena/leaderboard?track=admin&mode=solo").data
    assert lb["entries"][0]["wins"] == 0
    assert lb["entries"][0]["draws"] == 0
    assert lb["entries"][0]["losses"] == 1


def test_hybrid_bundle_native_broker_relative_scoring_permuted_ffa_and_compiler_fixes(seeded_env):
    """Comprehensive verification of:
    1. No recursive `-I` header shadowing (engine/Math/Math.h does not hijack <cmath>/<math.h> on macOS).
    2. Safe `-D<NAME>=<VAL>` defines work, while unsupported extra_flags fail explicitly (no silent drop).
    3. Native engine auditor strips comments & dead platform #ifdefs without weakening untrusted bot checks.
    4. Hybrid file_bundle (army.json + optional commander.cpp) + ENGINE_API.run_native_with_bots
       (@@BOT_SEND / @@BOT_REQ_ALL / END-terminated multi-line bot replies / output_binary_files / gzip).
    5. Multi-mode draft detail API + preview-replay?mode_key=melee4 + GET /benchmarks/plan.
    6. Cross-submission field-relative scoring (`scenario_relative_cost_log2`) on Admin & Player Tracks
       + 4P FFA exact 3!=6 neighbor permutations (`balanced_pods_seat_permuted`).
    7. ENGINE_API.compile_and_run_bundle(bundle=...) keyword compatibility.
    """
    c_admin = _client(seeded_env["admin_key"])
    c_alice = _client(seeded_env["alice_key"])

    # Verify unsupported extra_flags is rejected explicitly (never silently dropped)
    import json
    from engine.sandbox import compile_cpp_sources, SafeEngineRunner

    ok_bad, _, err_bad = compile_cpp_sources(
        {"a.cpp": "int main(){return 0;}"},
        extra_flags=["-funsafe-math-optimizations"],
    )
    assert ok_bad is False
    assert "extra_flags" in err_bad

    # Verify compile_and_run_bundle accepts `bundle=` keyword argument cleanly
    eng_probe = SafeEngineRunner()
    res_kw = eng_probe.compile_and_run_bundle(
        bundle={"files": {"main.cpp": "#include <iostream>\nint main(){ std::cout << 77 << '\\n'; return 0; }"}},
        compile_sources=["main.cpp"],
    )
    assert res_kw["ok"] is True and res_kw["stdout"].strip() == "77"

    # A native engine header with a colliding name and a comment mentioning system().
    math_h = textwrap.dedent(
        r"""
        #pragma once
        /// Coordinate system (world space) helper comment that must NOT trigger false positives!
        inline int scale_det(int v) { return v * MY_DET_SCALE; }
        """
    ).strip()
    if os.name != "nt":
        # These platform branches are inactive on POSIX. The Windows sandbox
        # must still reject the Windows API in an active branch.
        math_h += textwrap.dedent(
            r"""

            #ifdef _WIN32
            #include <windows.h>
            #elif defined(JPH_CPU_RISCV)
            static inline float rsqrt_fake(float x) { asm("nop"); return x; }
            #endif
            """
        )

    # Pure sandboxed C++ engine using platform-brokered @@BOT_SEND / @@BOT_REQ_ALL protocol!
    broker_engine_cpp = textwrap.dedent(
        r"""
        #include <cmath>
        #include <fstream>
        #include <iostream>
        #include <sstream>
        #include <string>
        #include <vector>
        #include "Math/Math.h"

        int main(int argc, char** argv) {
            int nseats = (argc > 1) ? std::stoi(argv[1]) : 1;
            std::vector<int> costs(nseats, 100);
            for (int s = 0; s < nseats; ++s) {
                std::ifstream fin("army_" + std::to_string(s) + ".txt");
                if (fin) fin >> costs[s];
            }
            // Send init header to each seat
            for (int s = 0; s < nseats; ++s) {
                std::cout << "@@BOT_SEND " << s << " 1\nINIT " << s << " " << costs[s] << "\n" << std::flush;
            }
            // Broadcast tick 0 to ALL seats in parallel via @@BOT_REQ_ALL
            std::cout << "@@BOT_REQ_ALL " << nseats << "\n";
            for (int s = 0; s < nseats; ++s) {
                std::cout << s << " 1\nTICK 0 " << costs[s] << "\n";
            }
            std::cout << std::flush;

            std::vector<int> powers(nseats, 0);
            for (int k = 0; k < nseats; ++k) {
                std::string hdr;
                if (!std::getline(std::cin, hdr)) break;
                std::istringstream iss(hdr);
                std::string tag, status;
                int sid = 0, nlines = 0;
                iss >> tag >> sid >> status >> nlines;
                int bonus = 0;
                for (int l = 0; l < nlines; ++l) {
                    std::string rline;
                    std::getline(std::cin, rline);
                    if (rline.rfind("ORDER ", 0) == 0) {
                        bonus += std::stoi(rline.substr(6));
                    }
                }
                if (sid >= 0 && sid < nseats) {
                    powers[sid] = scale_det(bonus) + (int)std::round(std::sqrt((double)costs[sid]));
                }
            }
            // Write binary replay blob
            std::ofstream bout("replay.bin", std::ios::binary);
            bout << "WRP1:" << nseats << ":" << powers[0];
            bout.close();

            for (int s = 0; s < nseats; ++s) {
                std::cout << "SCORE " << s << " " << powers[s] << " " << costs[s] << "\n";
            }
            return 0;
        }
        """
    ).strip()

    commander_cpp = textwrap.dedent(
        r"""
        #include <iostream>
        #include <string>
        int main() {
            std::string tok;
            int seat = 0, cost = 0;
            if (!(std::cin >> tok >> seat >> cost)) return 0;
            int tick = 0, c2 = 0;
            while (std::cin >> tok >> tick >> c2) {
                std::cout << "ORDER 5\nORDER 3\nEND\n" << std::flush;
            }
            return 0;
        }
        """
    ).strip()

    hybrid_referee = textwrap.dedent(
        r'''
        import base64
        import gzip
        import json

        class ArenaReferee:
            def setup(self, mode_key, map_name, seed, participants):
                self.mode_key = mode_key
                self.map_name = map_name
                self.participants = participants
                self.res = None
                return {"headers": ["" for _ in participants], "world": {"width": 10.0, "depth": 10.0}, "actors_meta": []}

            def observe(self, seat):
                return ""

            def step(self, raw_actions):
                n = len(self.participants)
                extra_files = {}
                costs = []
                for s in range(n):
                    bfiles = self.participants[s].get("bundle_files") or {}
                    army = json.loads(bfiles.get("army.json") or "{}")
                    cost = int(army.get("cost", 100))
                    costs.append(cost)
                    extra_files[f"army_{s}.txt"] = f"{cost}\n"

                run = ENGINE_API.run_native_with_bots(
                    args=[str(n)],
                    extra_files=extra_files,
                    output_binary_files=["replay.bin"],
                    seat_bots=list(range(n)),
                    bot_end_marker="END",
                    bot_step_timeout_ms=2000,
                    bot_first_step_timeout_ms=3000,
                    timeout_sec=15.0,
                )
                powers = [0] * n
                for line in (run.get("stdout") or "").splitlines():
                    if line.startswith("SCORE "):
                        _, sid, pwr, _ = line.split()
                        powers[int(sid)] = int(pwr)

                bin_b64 = (run.get("output_binary_files") or {}).get("replay.bin", "")
                gz_b64 = base64.b64encode(gzip.compress(base64.b64decode(bin_b64) if bin_b64 else b"")).decode("ascii")

                if self.mode_key == "campaign":
                    # Requires commander.cpp bonus (powers[0] >= 16 because (5+3)*2 = 16) to pass!
                    passed = bool(run.get("ok") and powers[0] >= 16)
                    scores = [float(powers[0]) if passed else 0.0]
                    winners = [0] if passed else []
                    ranks = [1]
                    stats = [{"seat": 0, "passed": passed, "cost": costs[0], "power": powers[0]}]
                else:
                    # 4P melee ranked by power (with tie-breaking)
                    order = sorted(range(n), key=lambda i: (-powers[i], i))
                    ranks = [0] * n
                    scores = [0.0] * n
                    pts = [100.0, 60.0, 30.0, 10.0]
                    for r_idx, s_idx in enumerate(order):
                        ranks[s_idx] = r_idx + 1
                        scores[s_idx] = pts[r_idx] if r_idx < len(pts) else 0.0
                    winners = [order[0]]
                    stats = [{"seat": s, "power": powers[s], "cost": costs[s]} for s in range(n)]

                self.res = {
                    "winner_seats": winners,
                    "winner_team": None,
                    "ranks": ranks,
                    "scores": scores,
                    "stats": stats,
                    "events": [{"t": 0, "text": f"{self.mode_key} powers={powers}"}],
                    "duration_steps": 1,
                    "summary": f"{self.mode_key} powers={powers}",
                    "replay_doc": {
                        "protocol": "custom-html-v1",
                        "viewer_template": "viewer/index.html",
                        "payload": {"mode": self.mode_key, "powers": powers, "gz_b64": gz_b64},
                    },
                }
                return True, None

            def result(self):
                return self.res
        '''
    ).strip()

    def make_bundle(cost, with_cmd=True):
        files = {"army.json": json.dumps({"cost": cost})}
        if with_cmd:
            files["commander.cpp"] = commander_cpp
        return {"files": files}

    r_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "hybrid-war-test",
            "name": "混合指挥压测场",
            "summary": "验证 hybrid file_bundle + brokered native_engine + relative_cost_log2 + 4P 全排列",
            "manifest": {
                "interaction_model": "single_shot",
                "submission_format": "file_bundle",
                "avatar_mode": "none",
                "bundle_schema": {
                    "required_files": ["army.json"],
                    "bot_entry": "commander.cpp",
                    "bot_optional": True,
                },
                "cpp_sdk": {"std": "c++17", "opt": "-O2", "extra_flags": ["-ffp-contract=off"]},
                "native_engine": {
                    "sources": ["engine/sim.cpp"],
                    "include_dirs": ["engine"],
                    "std": "c++17",
                    "opt": "-O2",
                    "extra_flags": ["-ffp-contract=off", "-DMY_DET_SCALE=2"],
                    "output_name": "hybrid_sim",
                },
                "modes": [
                    {
                        "key": "campaign",
                        "label": "闯关赛",
                        "player_count": 1,
                        "rating_engine": "scenario_relative_cost_log2",
                        "scoring_params": {"metric_key": "cost", "pass_key": "passed", "floor_score": 20.0, "max_score": 100.0, "penalty_per_doubling": 25.0},
                        "scenarios": [{"key": "lv1", "label": "第1关"}],
                    },
                    {
                        "key": "melee4",
                        "label": "四人混战",
                        "player_count": 4,
                        "rating_engine": "numeric_score_mean",
                        "scenarios": [{"key": "island", "label": "沙洲"}],
                    },
                ],
                "overall_ranking": {"strategy": "weighted_average", "weights": {"campaign": 0.6, "melee4": 0.4}},
                "benchmark_policy": {
                    "stochasticity": "none",
                    "modes": {
                        "campaign": {"pairing": "solo_suite", "scenarios": ["lv1"], "seeds": [1]},
                        "melee4": {"pairing": "balanced_pods_seat_permuted", "scenarios": ["island"], "seeds": [1], "rotations": 6},
                    },
                },
            },
            "brief_md": "# 混合指挥压测场",
            "starter_code": make_bundle(100, True),
            "referee_code": hybrid_referee,
            "package_files": {
                "engine/Math/Math.h": math_h,
                "engine/sim.cpp": broker_engine_cpp,
                "viewer/index.html": "<!doctype html><html><body>Hybrid 3D</body></html>",
            },
            "smoke_bots": {
                "with_cmd": make_bundle(100, True),
                "no_cmd": make_bundle(120, False),
            },
        },
        format="json",
    )
    assert r_draft.status_code == 201, r_draft.data
    vid = r_draft.data["version_id"]
    assert vid == r_draft.data["version"]["id"]

    # Draft detail endpoint works (previously 404!)
    r_det = c_admin.get(f"/api/v1/admin/arenas/drafts/{vid}")
    assert r_det.status_code == 200
    assert "engine/Math/Math.h" in r_det.data["package_file_keys"]

    # Validation gate compiles Math/Math.h cleanly with -DMY_DET_SCALE=2 and runs BOTH modes with commander.cpp!
    r_val = c_admin.post(f"/api/v1/admin/arenas/drafts/{vid}/validate")
    assert r_val.status_code == 200, r_val.data
    assert r_val.data["passed"] is True
    assert set(r_val.data["version"]["available_preview_modes"]) == {"campaign", "melee4"}

    # Multi-mode preview-replay respects ?mode_key=melee4!
    r_prev_c = c_admin.get(f"/api/v1/admin/arenas/drafts/{vid}/preview-replay?mode_key=campaign")
    assert r_prev_c.status_code == 200
    assert r_prev_c.data["replay"]["mode"] == "campaign"
    assert r_prev_c.data["replay"]["payload"]["powers"][0] >= 16  # commander.cpp + -DMY_DET_SCALE=2 ran!

    r_prev_m = c_admin.get(f"/api/v1/admin/arenas/drafts/{vid}/preview-replay?mode_key=melee4")
    assert r_prev_m.status_code == 200
    assert r_prev_m.data["replay"]["mode"] == "melee4"
    assert len(r_prev_m.data["replay"]["payload"]["powers"]) == 4

    # Publish & add 4 benchmark entries (cost 100, 200, 400, and 150 without commander!)
    assert c_admin.post(f"/api/v1/admin/arenas/drafts/{vid}/publish").status_code == 200
    for lbl, cost, has_c in [
        ("CheapModel + Codex", 100, True),
        ("MidModel + Codex", 200, True),
        ("HeavyModel + Codex", 400, True),
        ("NoCmdModel + Codex", 150, False),
    ]:
        rb = c_admin.post(
            "/api/v1/admin/arenas/hybrid-war-test/benchmarks",
            {"label": lbl, "model_name": lbl.split()[0], "harness_name": "Codex", "voxel_slug": "deepseek", "files": make_bundle(cost, has_c)["files"]},
            format="json",
        )
        assert rb.status_code == 201, rb.data

    # GET /benchmarks/plan works & schedules exact 3!=6 permutations for melee4 + 4 campaign = 10 matches!
    r_plan = c_admin.get("/api/v1/admin/arenas/hybrid-war-test/benchmarks/plan")
    assert r_plan.status_code == 200, r_plan.data
    assert r_plan.data["per_mode_counts"]["campaign"] == 4
    assert r_plan.data["per_mode_counts"]["melee4"] == 6

    r_tour = c_admin.post("/api/v1/admin/arenas/hybrid-war-test/benchmarks/run-tournament", {"sync": True}, format="json")
    assert r_tour.status_code == 200
    assert r_tour.data["completed"] == 10

    # Verify exact relative cost log2 scoring on Admin Campaign Leaderboard!
    # Best passing cost = 100 -> Cheap=100.0, Mid(200)=75.0, Heavy(400)=50.0, NoCmd(failed)=0.0!
    lb_c = c_admin.get("/api/v1/arenas/hybrid-war-test/leaderboard?track=admin&mode=campaign").data
    scores_by_name = {e["name"]: e["rating"] for e in lb_c["entries"]}
    assert scores_by_name["CheapModel + Codex"] == 100.0
    assert scores_by_name["MidModel + Codex"] == 75.0
    assert scores_by_name["HeavyModel + Codex"] == 50.0
    assert scores_by_name["NoCmdModel + Codex"] == 0.0

    # Now Player submits UltraCheap (cost 50 -> beats official best 100 -> 100 - 25*log2(0.5) = 125.0!)
    ch_w = c_alice.post("/api/v1/characters", {"name": "SunTzuBot", "voxel_slug": "sol"}, format="json").data["character"]["slug"]
    assert c_alice.post(
        "/api/v1/arenas/hybrid-war-test/submissions",
        {"character_slug": ch_w, "files": make_bundle(50, True)["files"]},
        format="json",
    ).status_code == 201
    r_pe = c_alice.post("/api/v1/arenas/hybrid-war-test/player-eval", {"character_slug": ch_w, "sync": True}, format="json")
    assert r_pe.status_code == 200, r_pe.data

    # K+1 Shadow Tournament: SunTzuBot (cost 50) becomes the new field best in its shadow run (100.0),
    # pushing CheapModel (cost 100 = 2x best) down from 100.0 to 75.0 (-25.0) inside SunTzuBot's shadow detail,
    # while the Official Admin Leaderboard stays completely untouched (CheapModel = 100.0)!
    lb_pc = c_alice.get("/api/v1/arenas/hybrid-war-test/leaderboard?track=player&mode=campaign").data
    assert len(lb_pc["entries"]) == 1
    p_entry = lb_pc["entries"][0]
    assert p_entry["name"] == "SunTzuBot"
    assert p_entry["is_reference"] is False
    assert p_entry["rating"] == 100.0
    assert p_entry["shadow_rank"] == 1
    assert p_entry["officials_beaten"] == 4
    assert p_entry["officials_total"] == 4
    sh_by_name = {s["name"]: s for s in p_entry["shadow_standings"]}
    assert sh_by_name["SunTzuBot"]["rating"] == 100.0
    assert sh_by_name["CheapModel + Codex"]["rating"] == 75.0
    assert sh_by_name["CheapModel + Codex"]["official_rating"] == 100.0
    assert sh_by_name["CheapModel + Codex"]["rating_delta"] == -25.0

    # Verify Admin Leaderboard is 100% untouched by SunTzuBot!
    lb_admin_after = c_admin.get("/api/v1/arenas/hybrid-war-test/leaderboard?track=admin&mode=campaign").data
    admin_scores = {e["name"]: e["rating"] for e in lb_admin_after["entries"]}
    assert admin_scores["CheapModel + Codex"] == 100.0
    assert admin_scores["HeavyModel + Codex"] == 50.0


def test_anti_leak_guards_replay_isolation_viewer_assets_and_starter_gate(seeded_env):
    """Verify all 4 anti-leak protections:
    1. Benchmark Ticket (`vaa_bt_...`) is blocked (403) from browsing matches or reading ANY replay.
    2. Non-admin player API key is blocked (403) from reading Admin Benchmark or OTHER players' replays,
       while STILL allowed (200) to inspect its OWN character's replays.
    3. Unauthenticated web spectator & Admin retain 200 access to replays.
    4. `/api/v1/arenas/versions/<id>/assets/<path>` strictly allows ONLY `viewer/` files (403 for hidden/level JSONs).
    5. `arena_gate.py` rejects a large `starter_code` that duplicates a `smoke_bot` or aces a solo level (`starter_anti_leak`).
    """
    c_admin = _client(seeded_env["admin_key"])
    c_alice = _client(seeded_env["alice_key"])
    c_bob = _client(seeded_env["bob_key"])
    c_web = APIClient()

    # Seed 2 official boomerang benchmarks and run 1 official match
    b1 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {"label": "AntiLeakA", "model_name": "MA", "harness_name": "HA", "voxel_slug": "deepseek", "code": BOOMERANG_STARTER_BOT},
        format="json",
    ).data["entry"]["id"]
    b2 = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks",
        {"label": "AntiLeakB", "model_name": "MB", "harness_name": "HB", "voxel_slug": "opus", "code": BOOMERANG_STARTER_BOT},
        format="json",
    ).data["entry"]["id"]
    assert c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmarks/run-tournament",
        {"sync": True, "mode_configs": {"duel": {"enabled": True, "scenarios": ["twinlakes"], "seeds": [101], "swap_seats": False}, "ffa4": {"enabled": False}}, "workers": 1},
        format="json",
    ).status_code == 200
    admin_matches = c_admin.get("/api/v1/matches?arena=boomerang&track=admin_benchmark").data["matches"]
    assert len(admin_matches) >= 1
    admin_match_id = admin_matches[0]["id"]

    # Alice creates a character, submits, and runs a player eval match
    ch_a = c_alice.post("/api/v1/characters", {"name": "AlicePrivate", "voxel_slug": "deepseek"}, format="json").data["character"]["slug"]
    assert c_alice.post("/api/v1/arenas/boomerang/submissions", {"character_slug": ch_a, "code": BOOMERANG_STARTER_BOT}, format="json").status_code == 201
    assert c_alice.post("/api/v1/arenas/boomerang/player-eval", {"character_slug": ch_a, "modes": ["duel"], "sync": True}, format="json").status_code == 200
    alice_matches = c_alice.get(f"/api/v1/matches?arena=boomerang&characters={ch_a}").data["matches"]
    assert len(alice_matches) >= 1
    alice_match_id = alice_matches[0]["id"]

    # 1. Benchmark ticket holder gets 403 on matches list, match detail, and match replay!
    r_slot = c_admin.post(
        "/api/v1/admin/arenas/boomerang/benchmark-slots",
        {"model_name": "ExamModel", "harness_name": "ExamH", "voxel_slug": "qwen"},
        format="json",
    )
    assert r_slot.status_code == 201
    c_ticket = _client(r_slot.data["ticket_token"])
    assert c_ticket.get("/api/v1/matches?arena=boomerang").status_code == 403
    assert c_ticket.get(f"/api/v1/matches/{admin_match_id}").status_code == 403
    assert c_ticket.get(f"/api/v1/matches/{admin_match_id}/replay").status_code == 403
    assert c_ticket.get(f"/api/v1/matches/{alice_match_id}/replay").status_code == 403

    # 2. Non-admin API keys: blocked on Admin Benchmark & other players' replays, allowed on OWN replays!
    assert c_alice.get("/api/v1/matches?arena=boomerang&track=admin_benchmark").status_code == 403
    assert c_alice.get(f"/api/v1/matches/{admin_match_id}/replay").status_code == 403
    assert c_alice.get(f"/api/v1/matches/{alice_match_id}/replay").status_code == 200
    assert c_bob.get(f"/api/v1/matches/{alice_match_id}/replay").status_code == 403
    assert c_bob.get(f"/api/v1/matches/{admin_match_id}/replay").status_code == 403

    # 3. Web browser spectator & Admin keep 200 access to replays!
    assert c_web.get(f"/api/v1/matches/{admin_match_id}/replay").status_code == 200
    assert c_web.get(f"/api/v1/matches/{alice_match_id}/replay").status_code == 200
    assert c_admin.get(f"/api/v1/matches/{admin_match_id}/replay").status_code == 200

    # 4. Viewer asset endpoint strictly enforces `viewer/` prefix!
    import json
    big_solution = json.dumps({"solution.json": json.dumps({"weights": [round(i * 0.123456, 6) for i in range(400)]})})
    weak_starter = json.dumps({"solution.json": json.dumps({"weights": []})})
    solo_referee = """
import json
class ArenaReferee:
    def setup(self, mode_key, map_name, seed, participants):
        self.p = participants[0]
        self.score = 0.0
        return {"headers": [""], "world": {"width": 6, "depth": 6, "grid": {"nx": 2, "ny": 2, "cells": [[0,0],[0,0]], "collapse_waves": [[-1,-1],[-1,-1]]}}, "actors_meta": [], "prop_defs": {}, "tick_rate": 10}
    def observe(self, seat): return "GO\\n"
    def step(self, raw_actions):
        bf = self.p.get("bundle_files") or {}
        d = json.loads(bf.get("solution.json", "{}"))
        self.score = 100.0 if len(d.get("weights", [])) >= 100 else 0.0
        return True, {"t": 1, "actors": [], "props": [], "fx": [], "hud": {}}
    def result(self):
        return {
            "winner_seats": [0] if self.score >= 50 else [],
            "ranks": [1],
            "scores": [self.score],
            "stats": [{"seat": 0, "passed": self.score >= 50}],
            "events": [], "duration_steps": 1, "summary": f"score={self.score}",
            "replay_doc": {"protocol": "custom-html-v1", "viewer_template": "viewer/index.html", "payload": {"score": self.score}},
        }
"""
    manifest = {
        "schema_version": 1, "slug": "anti-leak-gate-test", "name": "AntiLeak Gate Test",
        "interaction_model": "single_shot", "submission_format": "file_bundle", "avatar_mode": "none",
        "bundle_schema": {"required_files": ["solution.json"]},
        "modes": [{"key": "solo", "label": "Solo", "player_count": 1, "maps": ["lvl1"], "rating_engine": "numeric_score_mean"}],
    }
    pkg = {"viewer/index.html": "<html><body>viewer</body></html>", "hidden/secret_cases.json": '{"secret": true}'}

    # 5a. Draft where starter_code leaks the big 100-point solution -> MUST FAIL starter_anti_leak!
    r_bad_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "anti-leak-gate-test", "name": "AntiLeak Gate Test", "summary": "Test",
            "manifest": manifest, "brief_md": "# Rules",
            "starter_code": big_solution,
            "referee_code": solo_referee,
            "smoke_bots": {"ref_bot": big_solution},
            "package_files": pkg,
        },
        format="json",
    )
    assert r_bad_draft.status_code == 201
    bad_ver_id = r_bad_draft.data["version"]["id"]
    r_val_bad = c_admin.post(f"/api/v1/admin/arenas/drafts/{bad_ver_id}/validate")
    assert r_val_bad.status_code == 400
    assert r_val_bad.data["passed"] is False
    anti_chk = next(c for c in r_val_bad.data["report"]["checks"] if c["check"] == "starter_anti_leak")
    assert anti_chk["ok"] is False

    # Viewer asset endpoint check on bad_ver_id: viewer/ -> 200, hidden/ -> 403!
    assert c_web.get(f"/api/v1/arenas/versions/{bad_ver_id}/assets/viewer/index.html").status_code == 200
    assert c_web.get(f"/api/v1/arenas/versions/{bad_ver_id}/assets/hidden/secret_cases.json").status_code == 403

    # 5b. Draft with clean minimal 0-score starter_code -> PASSES validation gate!
    r_good_draft = c_admin.post(
        "/api/v1/admin/arenas/drafts",
        {
            "slug": "anti-leak-gate-test", "name": "AntiLeak Gate Test", "summary": "Test",
            "manifest": manifest, "brief_md": "# Rules",
            "starter_code": weak_starter,
            "referee_code": solo_referee,
            "smoke_bots": {"ref_bot": big_solution},
            "package_files": pkg,
        },
        format="json",
    )
    assert r_good_draft.status_code == 201
    good_ver_id = r_good_draft.data["version"]["id"]
    r_val_good = c_admin.post(f"/api/v1/admin/arenas/drafts/{good_ver_id}/validate")
    assert r_val_good.status_code == 200
    assert r_val_good.data["passed"] is True, r_val_good.data["report"]


def test_versioned_practice_batch_and_public_kit(seeded_env):
    from io import BytesIO
    from zipfile import ZipFile

    from apps.arenas.models import Arena
    from engine.practice import validate_practice_assets

    version = Arena.objects.get(slug="boomerang").active_version
    version.manifest = {
        **version.manifest,
        "practice": {"public_files": ["README.md"], "public_only": True, "seeds": [101, 202]},
    }
    version.package_files = {"README.md": "explanation", "secret/stonecircle.txt": "hidden terrain"}
    assert validate_practice_assets(version.manifest, version.package_files) == []
    bad_manifest = {**version.manifest, "practice": {"public_files": ["C:/escape.txt"]}}
    assert validate_practice_assets(bad_manifest, version.package_files)
    version.save(update_fields=["manifest", "package_files"])

    admin = _client(seeded_env["admin_key"])
    slot = admin.post(
        "/api/v1/admin/arenas/boomerang/benchmark-slots",
        {"model_name": "Practice Test", "harness_name": "Test", "voxel_slug": "gemini", "prompt_version": "v1"},
        format="json",
    )
    assert slot.status_code == 201
    assert "recommended_cases" in slot.data["prompt"]
    agent = _client(slot.data["ticket_token"])
    info = agent.get("/api/v1/benchmark-ticket").data["practice"]
    assert set(info["modes"][0]["map_names"]) == {"twinlakes", "yinyang"}
    assert {(row["seed"], row["seat"]) for row in info["recommended_cases"]} == {
        (101, 0), (101, 1), (202, 0), (202, 1)
    }

    anonymous = _client()
    assert anonymous.get(info["kit_url"]).status_code == 401
    for client, url in ((agent, info["kit_url"]), (anonymous, "/api/v1/arenas/boomerang/practice-kit.zip")):
        response = client.get(url)
        assert response.status_code == 200
        with ZipFile(BytesIO(response.content)) as kit:
            assert kit.namelist() == ["README.md"]
            assert kit.read("README.md") == b"explanation"

    before = Match.objects.count()
    for client, url in ((agent, "/api/v1/benchmark-ticket/dry-run"),
                        (_client(seeded_env["alice_key"]), "/api/v1/arenas/boomerang/dry-run")):
        hidden = {"code": BOOMERANG_STARTER_BOT, "map_name": "stonecircle"}
        assert client.post(url, hidden, format="json").status_code == 400
        assert client.post(url, {"code": BOOMERANG_STARTER_BOT, "cases": [{}] * 17}, format="json").status_code == 400

    cases = [
        {"map_name": "twinlakes", "seed": 101, "seat": 0},
        {"map_name": "yinyang", "seed": 202, "seat": 1, "opponent": info["opponents"][0]},
    ]
    result = agent.post("/api/v1/benchmark-ticket/dry-run", {"code": BOOMERANG_STARTER_BOT, "cases": cases}, format="json")
    assert result.status_code == 200
    assert result.data["passed"] and result.data["matches"] == 2
    assert [(row["map_name"], row["seed"], row["your_seat"]) for row in result.data["cases"]] == [
        ("twinlakes", 101, 0), ("yinyang", 202, 1),
    ]
    assert Match.objects.count() == before
    assert agent.get("/api/v1/benchmark-ticket").status_code == 200


def test_sandbox_bot_transport_drains_stderr_and_times_out_blocked_stdin():
    from engine.sandbox import BotProcess

    noisy = BotProcess(
        'import sys\n'
        'sys.stdin.readline()\n'
        'sys.stderr.write("debug\\n" * 20000 + "end of log\\n")\n'
        'sys.stderr.flush()\n'
        'print("0 0 0 0 0 0", flush=True)\n',
        first_step_timeout_ms=4000,
    )
    try:
        assert noisy.start()
        assert noisy.send("begin\n")
        assert noisy.read_line() == ("0 0 0 0 0 0", False)
        assert noisy.stderr_tail[-1] == "end of log"
        assert len(noisy.stderr_tail) <= 10
    finally:
        noisy.close()

    stalled = BotProcess("import time\ntime.sleep(20)\n", first_step_timeout_ms=250)
    try:
        assert stalled.start()
        assert not stalled.send("x" * 131072)
        assert stalled.crashed and stalled.timeouts == 1
        assert "stopped reading stdin" in stalled.error_reason
    finally:
        stalled.close()
