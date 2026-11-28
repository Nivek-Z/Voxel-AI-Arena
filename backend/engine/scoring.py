"""Pluggable, manifest-driven rating & leaderboard engines for diverse arena formats.

Supported engines:
- elo: Classic 1v1 Elo (base 1500, K=32)
- ffa_elo: Multi-player pairwise Elo scaled by 1/(N-1)
- bradley_terry: Pairwise Bradley-Terry MLE with 1 virtual draw regularization (Elo scale, centered at 1500)
- bradley_terry_ffa: Extracts all C(N,2) pairwise score comparisons per FFA match and fits Bradley-Terry
- anchored_bradley_terry: Player rating calibrated by Fixed-Anchor Bradley-Terry MLE against Official Benchmarks
- anchored_bradley_terry_ffa: Multi-player score-based Fixed-Anchor Bradley-Terry MLE against Official Benchmarks
- win_rate: Pure win-rate percentage (0..100%)
- numeric_score / numeric_score_mean: Mean score across scenarios (supports higher_is_better True or False)
- numeric_score_sum: Sum of scores across scenarios (supports higher_is_better True or False)
- numeric_score_max: Best (highest) single-run score
- numeric_score_min: Best (lowest) single-run score (default higher_is_better=False, e.g. cost / lap time)
- composite: Multi-mode aggregation supporting weighted_average, weighted_sum, and normalized_percentile
"""
import math
from typing import Any, Dict, List, Optional, Tuple

RELATIVE_ENGINES = {
    "scenario_relative_cost_log2",
    "scenario_relative_ratio",
    "scenario_relative_minmax",
}
NUMERIC_ENGINES = {
    "numeric_score",
    "numeric_score_mean",
    "numeric_score_sum",
    "numeric_score_max",
    "numeric_score_min",
    "numeric_score_geomean",
} | RELATIVE_ENGINES
BT_ENGINES = {"bradley_terry", "bradley_terry_ffa", "anchored_bradley_terry", "anchored_bradley_terry_ffa"}


def is_relative_engine(engine_name: str) -> bool:
    return engine_name in RELATIVE_ENGINES


def is_numeric_engine(engine_name: str) -> bool:
    return engine_name in NUMERIC_ENGINES


def default_higher_is_better(engine_name: str, mode_cfg: Optional[Dict[str, Any]] = None) -> bool:
    if mode_cfg and "higher_is_better" in mode_cfg and mode_cfg["higher_is_better"] is not None:
        return bool(mode_cfg["higher_is_better"])
    if engine_name == "numeric_score_min":
        return False
    return True


def resolve_leaderboard_schema(
    manifest: Optional[Dict[str, Any]],
    mode_cfg: Optional[Dict[str, Any]],
    *,
    engine_name: str,
    track: str = "admin",
    is_overall: bool = False,
) -> Dict[str, Any]:
    """Build a normalized declarative leaderboard table schema for the frontend.

    Allows any future arena to customize metric labels, units, sort direction, column visibility,
    and arbitrary extra aggregated stats columns via `manifest.leaderboard_schema` or `mode.leaderboard_schema`.
    """
    manifest = manifest or {}
    mode_cfg = mode_cfg or {}
    higher_is_better = default_higher_is_better(engine_name, mode_cfg)
    numeric = is_numeric_engine(engine_name)
    is_solo = int(mode_cfg.get("player_count", 2)) == 1 if mode_cfg else numeric

    if engine_name == "numeric_score_sum":
        def_label = "总分"
    elif engine_name == "numeric_score_max":
        def_label = "最高分"
    elif engine_name == "numeric_score_min":
        def_label = "最优值"
    elif engine_name == "numeric_score_geomean":
        def_label = "几何均值"
    elif engine_name in RELATIVE_ENGINES:
        def_label = "闯关分"
    elif engine_name in ("numeric_score", "numeric_score_mean"):
        def_label = "均分"
    elif engine_name == "win_rate":
        def_label = "胜率"
    elif engine_name == "composite":
        strat = (manifest.get("overall_ranking") or {}).get("strategy", "weighted_average")
        def_label = "综合指数" if strat == "normalized_percentile" else "综合分"
    else:
        def_label = "实力分"

    base: Dict[str, Any] = {
        "primary_label": def_label,
        "primary_unit": "%" if engine_name == "win_rate" else "",
        "decimals": 2 if numeric else 1,
        "higher_is_better": higher_is_better,
        "show_ci": engine_name in BT_ENGINES,
        "show_win_rate": not (numeric or is_solo),
        "show_avg_score": not (numeric or is_solo),
        "matches_label": "关卡" if is_solo else "对局",
        "extra_columns": [],
    }

    global_override = manifest.get("leaderboard_schema") or {}
    mode_override = (
        (manifest.get("overall_ranking") or {}).get("leaderboard_schema") or {}
        if is_overall
        else (mode_cfg.get("leaderboard_schema") or {})
    )

    merged = {**base}
    for src in (global_override, mode_override):
        if not isinstance(src, dict):
            continue
        for k in ("primary_label", "primary_unit", "decimals", "higher_is_better", "show_ci", "show_win_rate", "show_avg_score", "matches_label"):
            if k in src and src[k] is not None:
                merged[k] = src[k]
        if isinstance(src.get("extra_columns"), list):
            clean_cols = []
            for col in src["extra_columns"][:6]:
                if isinstance(col, dict) and col.get("key"):
                    clean_cols.append(
                        {
                            "key": str(col["key"]),
                            "label": str(col.get("label") or col["key"]),
                            "agg": str(col.get("agg") or "mean"),
                            "unit": str(col.get("unit") or ""),
                            "decimals": int(col.get("decimals", 1)),
                        }
                    )
            merged["extra_columns"] = clean_cols

    # Respect mode-level higher_is_better if explicitly set on mode_cfg
    if "higher_is_better" in mode_cfg and mode_cfg["higher_is_better"] is not None:
        merged["higher_is_better"] = bool(mode_cfg["higher_is_better"])
    return merged


def _init_stat(entity_id: Any, meta: Dict[str, Any], *, default_rating: float = 1500.0) -> Dict[str, Any]:
    return {
        "entity_id": entity_id,
        "matches": 0,
        "wins": 0,
        "draws": 0,
        "losses": 0,
        "total_score": 0.0,
        "total_kills": 0,
        "rating": default_rating,
        "ci_low": None,
        "ci_high": None,
        "extra_metrics": {},
        "_extra_acc": {},
        **meta,
    }


def _accumulate_extra(st: Dict[str, Any], participant_stats: Dict[str, Any], extra_columns: List[Dict[str, Any]]):
    if not extra_columns or not isinstance(participant_stats, dict):
        return
    acc = st["_extra_acc"]
    for col in extra_columns:
        key = col["key"]
        raw = participant_stats.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool):
            val = 1.0 if raw else 0.0
        elif isinstance(raw, (int, float)) and math.isfinite(raw):
            val = float(raw)
        else:
            continue
        cur = acc.get(key)
        if cur is None:
            acc[key] = {"sum": val, "count": 1, "min": val, "max": val}
        else:
            cur["sum"] += val
            cur["count"] += 1
            if val < cur["min"]:
                cur["min"] = val
            if val > cur["max"]:
                cur["max"] = val


def _finalize_extra(st: Dict[str, Any], extra_columns: List[Dict[str, Any]]):
    acc = st.pop("_extra_acc", {}) or {}
    out: Dict[str, Optional[float]] = {}
    for col in extra_columns or []:
        key = col["key"]
        a = acc.get(key)
        if not a or a["count"] == 0:
            out[key] = None
            continue
        agg = col.get("agg", "mean")
        if agg == "sum":
            v = a["sum"]
        elif agg == "max":
            v = a["max"]
        elif agg == "min":
            v = a["min"]
        else:
            v = a["sum"] / a["count"]
        dec = int(col.get("decimals", 1))
        out[key] = int(round(v)) if dec == 0 else round(v, dec)
    st["extra_metrics"] = out


def _dedupe_team_participants(parts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse homogeneous multi-seat teams (e.g., 4v4 where one bot controls all 4 seats)
    into one logical record per entity_id so team matches count once rather than 16x.
    """
    grouped: Dict[Any, List[Dict[str, Any]]] = {}
    for p in parts:
        grouped.setdefault(p["entity_id"], []).append(p)
    if all(len(v) == 1 for v in grouped.values()):
        return parts
    out = []
    for eid, grp in grouped.items():
        first = grp[0]
        avg_score = sum(float(x.get("score", 0.0)) for x in grp) / len(grp)
        best_rank = min(int(x.get("rank", 1)) for x in grp)
        kills = sum(int((x.get("stats") or {}).get("kills", 0)) for x in grp)
        merged_stats = dict(first.get("stats") or {})
        if kills:
            merged_stats["kills"] = kills
        out.append(
            {
                **first,
                "entity_id": eid,
                "rank": best_rank,
                "score": avg_score,
                "is_winner": any(x.get("is_winner") for x in grp),
                "is_draw": all(x.get("is_draw") for x in grp),
                "stats": merged_stats,
            }
        )
    return out


def _pairwise_outcomes_from_match(participants: List[Dict[str, Any]], use_scores: bool = False) -> List[Tuple[Any, Any, float]]:
    """Return list of (entity_a, entity_b, score_a_in_0_0.5_1) for all pairs in a match."""
    logical = _dedupe_team_participants(participants)
    pairs: List[Tuple[Any, Any, float]] = []
    n = len(logical)
    for i in range(n):
        for j in range(i + 1, n):
            pa, pb = logical[i], logical[j]
            ea, eb = pa["entity_id"], pb["entity_id"]
            if ea == eb:
                continue
            if use_scores:
                sa, sb = float(pa.get("score", 0.0)), float(pb.get("score", 0.0))
                if abs(sa - sb) < 1e-9:
                    outcome = 0.5
                elif sa > sb:
                    outcome = 1.0
                else:
                    outcome = 0.0
            else:
                ra, rb = int(pa.get("rank", 1)), int(pb.get("rank", 1))
                if ra == rb:
                    outcome = 0.5
                elif ra < rb:
                    outcome = 1.0
                else:
                    outcome = 0.0
            pairs.append((ea, eb, outcome))
    return pairs


def compute_elo(
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    is_ffa: bool = False,
    k_factor: float = 32.0,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 1,
) -> List[Dict[str, Any]]:
    stats = {eid: _init_stat(eid, m) for eid, m in entity_meta.items()}

    for m in matches:
        parts = _dedupe_team_participants([p for p in m["participants"] if p["entity_id"] in stats])
        if not parts:
            continue
        for p in parts:
            st = stats[p["entity_id"]]
            st["matches"] += 1
            st["total_score"] += float(p.get("score", 0.0))
            st["total_kills"] += int((p.get("stats") or {}).get("kills", 0))
            _accumulate_extra(st, p.get("stats") or {}, extra_columns or [])
            if p.get("is_winner"):
                st["wins"] += 1
            elif p.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1

        pairs = _pairwise_outcomes_from_match(parts, use_scores=is_ffa)
        if not pairs:
            continue
        scale = 1.0 / max(1, len(parts) - 1) if is_ffa else 1.0
        deltas: Dict[Any, float] = {p["entity_id"]: 0.0 for p in parts}
        for ea, eb, sa in pairs:
            ra = stats[ea]["rating"]
            rb = stats[eb]["rating"]
            exp_a = 1.0 / (1.0 + 10.0 ** ((rb - ra) / 400.0))
            delta = k_factor * scale * (sa - exp_a)
            deltas[ea] += delta
            deltas[eb] -= delta
        for eid, d in deltas.items():
            stats[eid]["rating"] += d

    return _finalize_rows(list(stats.values()), extra_columns=extra_columns, higher_is_better=True, decimals=decimals)


def compute_win_rate(
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 1,
) -> List[Dict[str, Any]]:
    stats = {eid: _init_stat(eid, m, default_rating=0.0) for eid, m in entity_meta.items()}

    for m in matches:
        parts = _dedupe_team_participants([p for p in m["participants"] if p["entity_id"] in stats])
        for p in parts:
            st = stats[p["entity_id"]]
            st["matches"] += 1
            st["total_score"] += float(p.get("score", 0.0))
            st["total_kills"] += int((p.get("stats") or {}).get("kills", 0))
            _accumulate_extra(st, p.get("stats") or {}, extra_columns or [])
            if p.get("is_winner"):
                st["wins"] += 1
            elif p.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1

    for st in stats.values():
        m = st["matches"]
        st["rating"] = ((st["wins"] + 0.5 * st["draws"]) / m * 100.0) if m > 0 else 0.0

    return _finalize_rows(list(stats.values()), extra_columns=extra_columns, higher_is_better=True, decimals=decimals)


def compute_bradley_terry(
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    use_scores: bool = False,
    center: float = 1500.0,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 1,
) -> List[Dict[str, Any]]:
    """MM-algorithm Bradley-Terry matching meow-ai-arena's exact formulation:
    - Each played pair gets +1 virtual draw (0.5 / 0.5) so undefeated bots don't diverge.
    - Rating = center + 400 * log10(p_i) with mean normalized to `center`.
    - Also computes approximate 95% Wald confidence intervals from Fisher information.
    """
    stats = {eid: _init_stat(eid, m, default_rating=center) for eid, m in entity_meta.items()}
    eids = list(stats.keys())
    if not eids:
        return []

    wins: Dict[Tuple[Any, Any], float] = {}
    games: Dict[Tuple[Any, Any], float] = {}

    for m in matches:
        parts = _dedupe_team_participants([p for p in m["participants"] if p["entity_id"] in stats])
        if not parts:
            continue
        for p in parts:
            st = stats[p["entity_id"]]
            st["matches"] += 1
            st["total_score"] += float(p.get("score", 0.0))
            st["total_kills"] += int((p.get("stats") or {}).get("kills", 0))
            _accumulate_extra(st, p.get("stats") or {}, extra_columns or [])
            if p.get("is_winner"):
                st["wins"] += 1
            elif p.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1

        pairs = _pairwise_outcomes_from_match(parts, use_scores=use_scores)
        for ea, eb, sa in pairs:
            wins[(ea, eb)] = wins.get((ea, eb), 0.0) + sa
            wins[(eb, ea)] = wins.get((eb, ea), 0.0) + (1.0 - sa)
            games[(ea, eb)] = games.get((ea, eb), 0.0) + 1.0
            games[(eb, ea)] = games.get((eb, ea), 0.0) + 1.0

    # Add 1 virtual draw per played pair (exact meow-ai-arena regularization)
    played_pairs = set()
    for (ea, eb), g in list(games.items()):
        if ea < eb and g > 0:
            played_pairs.add((ea, eb))
    for ea, eb in played_pairs:
        wins[(ea, eb)] = wins.get((ea, eb), 0.0) + 0.5
        wins[(eb, ea)] = wins.get((eb, ea), 0.0) + 0.5
        games[(ea, eb)] = games.get((ea, eb), 0.0) + 1.0
        games[(eb, ea)] = games.get((eb, ea), 0.0) + 1.0

    active = [eid for eid in eids if stats[eid]["matches"] > 0]
    strength = {eid: 1.0 for eid in eids}

    if len(active) >= 2 and played_pairs:
        for _ in range(120):
            new_s = {}
            for ei in active:
                w_i = sum(wins.get((ei, ej), 0.0) for ej in active if ej != ei)
                denom = 0.0
                for ej in active:
                    if ej == ei:
                        continue
                    n_ij = games.get((ei, ej), 0.0)
                    if n_ij > 0:
                        denom += n_ij / (strength[ei] + strength[ej])
                if denom > 0 and w_i > 0:
                    new_s[ei] = w_i / denom
                else:
                    new_s[ei] = strength[ei]
            geo = math.exp(sum(math.log(max(v, 1e-9)) for v in new_s.values()) / len(new_s))
            max_diff = 0.0
            for ei in active:
                norm_v = new_s[ei] / geo
                max_diff = max(max_diff, abs(norm_v - strength[ei]))
                strength[ei] = norm_v
            if max_diff < 1e-8:
                break

    scale_factor = 400.0 / math.log(10.0)
    raw_ratings = {ei: center + scale_factor * math.log(max(strength[ei], 1e-9)) for ei in active}
    mean_r = sum(raw_ratings.values()) / len(raw_ratings) if raw_ratings else center

    for ei in active:
        r = center + (raw_ratings[ei] - mean_r)
        stats[ei]["rating"] = round(r, decimals)
        info = 0.0
        for ej in active:
            if ej == ei:
                continue
            n_ij = max(0.0, games.get((ei, ej), 0.0) - 1.0)
            if n_ij > 0:
                p_ij = strength[ei] / (strength[ei] + strength[ej])
                info += n_ij * p_ij * (1.0 - p_ij)
        if info > 0.25:
            se = scale_factor / math.sqrt(info)
            margin = min(250.0, 1.96 * se)
            stats[ei]["ci_low"] = round(r - margin, 1)
            stats[ei]["ci_high"] = round(r + margin, 1)

    return _finalize_rows(list(stats.values()), extra_columns=extra_columns, higher_is_better=True, decimals=decimals)


def compute_anchored_bradley_terry(
    matches: List[Dict[str, Any]],
    player_meta: Dict[Any, Dict[str, Any]],
    anchor_ratings: Dict[Any, float],
    *,
    use_scores: bool = False,
    center: float = 1500.0,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 1,
) -> List[Dict[str, Any]]:
    """Calibrate each Player's rating on the EXACT Admin Benchmark Elo scale by solving
    1D Fixed-Anchor Bradley-Terry MLE against the Admin Benchmark models they faced.

    - Official anchor ratings `anchor_ratings[anchor_id]` are held strictly FIXED (never altered by players).
    - Guarantees players and Admin reference lines live on the exact same calibrated scale:
      going 50/50 against a 1620 anchor yields rating 1620.0.
    - Adds a gentle 1-virtual-draw prior (0.5 / 1.0) against the mean anchor faced so 100% or 0%
      sweeps remain finite and well-calibrated.
    """
    stats = {pid: _init_stat(pid, m, default_rating=center) for pid, m in player_meta.items()}
    if not stats:
        return []

    scale_factor = 400.0 / math.log(10.0)
    # Per-player pairwise totals against each anchor_id
    p_wins: Dict[Any, Dict[Any, float]] = {pid: {} for pid in stats}
    p_games: Dict[Any, Dict[Any, float]] = {pid: {} for pid in stats}

    for m in matches:
        raw_parts = m.get("participants") or []
        player_parts = _dedupe_team_participants([p for p in raw_parts if p.get("role") == "player" and p["entity_id"] in stats])
        anchor_parts = _dedupe_team_participants([p for p in raw_parts if p.get("role") == "anchor"])
        if not player_parts:
            continue

        for pp in player_parts:
            pid = pp["entity_id"]
            st = stats[pid]
            st["matches"] += 1
            st["total_score"] += float(pp.get("score", 0.0))
            st["total_kills"] += int((pp.get("stats") or {}).get("kills", 0))
            _accumulate_extra(st, pp.get("stats") or {}, extra_columns or [])
            if pp.get("is_winner"):
                st["wins"] += 1
            elif pp.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1

            for ap in anchor_parts:
                aid = ap["entity_id"]
                if use_scores:
                    sa, sb = float(pp.get("score", 0.0)), float(ap.get("score", 0.0))
                    outcome = 0.5 if abs(sa - sb) < 1e-9 else (1.0 if sa > sb else 0.0)
                else:
                    ra, rb = int(pp.get("rank", 1)), int(ap.get("rank", 1))
                    outcome = 0.5 if ra == rb else (1.0 if ra < rb else 0.0)
                p_wins[pid][aid] = p_wins[pid].get(aid, 0.0) + outcome
                p_games[pid][aid] = p_games[pid].get(aid, 0.0) + 1.0

    for pid, st in stats.items():
        if st["matches"] == 0:
            continue
        faced = [(aid, g) for aid, g in p_games[pid].items() if g > 0]
        if not faced:
            st["rating"] = center
            continue

        # Convert each anchor's Admin rating into fixed log-strength: log(theta_j) = (R_j - center) / scale_factor
        anchor_logs = {aid: (float(anchor_ratings.get(aid, center)) - center) / scale_factor for aid, _ in faced}
        total_games = sum(g for _, g in faced)
        mean_log = sum(anchor_logs[aid] * g for aid, g in faced) / total_games
        target_wins = sum(p_wins[pid].get(aid, 0.0) for aid, _ in faced) + 0.5  # +1 virtual draw vs mean anchor faced

        def expected_wins(x_log: float) -> float:
            tot = 1.0 / (1.0 + math.exp(max(-40.0, min(40.0, mean_log - x_log))))
            for aid, g in faced:
                diff = max(-40.0, min(40.0, anchor_logs[aid] - x_log))
                tot += g / (1.0 + math.exp(diff))
            return tot

        # Monotonically increasing in x_log -> exact bisection
        lo, hi = -8.0, 8.0
        for _ in range(55):
            mid = 0.5 * (lo + hi)
            if expected_wins(mid) < target_wins:
                lo = mid
            else:
                hi = mid
        x_hat = 0.5 * (lo + hi)
        rating = center + scale_factor * x_hat
        st["rating"] = round(rating, decimals)

        # Fisher information (excluding virtual draw) for 95% CI
        info = 0.0
        for aid, g in faced:
            diff = max(-40.0, min(40.0, anchor_logs[aid] - x_hat))
            q = 1.0 / (1.0 + math.exp(diff))
            info += g * q * (1.0 - q)
        if info > 0.25:
            se = scale_factor / math.sqrt(info)
            margin = min(250.0, 1.96 * se)
            st["ci_low"] = round(rating - margin, 1)
            st["ci_high"] = round(rating + margin, 1)

    return _finalize_rows(list(stats.values()), extra_columns=extra_columns, higher_is_better=True, decimals=decimals)


def compute_numeric_score(
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    aggregation: str = "mean",
    higher_is_better: bool = True,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 2,
) -> List[Dict[str, Any]]:
    stats = {eid: _init_stat(eid, m, default_rating=0.0) for eid, m in entity_meta.items()}
    best_max: Dict[Any, float] = {}
    best_min: Dict[Any, float] = {}
    log_sums: Dict[Any, float] = {}

    for m in matches:
        for p in m["participants"]:
            eid = p["entity_id"]
            if eid not in stats:
                continue
            st = stats[eid]
            sc = float(p.get("score", 0.0))
            st["matches"] += 1
            st["total_score"] += sc
            st["total_kills"] += int((p.get("stats") or {}).get("kills", 0))
            _accumulate_extra(st, p.get("stats") or {}, extra_columns or [])
            if p.get("is_winner"):
                st["wins"] += 1
            elif p.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1
            best_max[eid] = sc if eid not in best_max else max(best_max[eid], sc)
            best_min[eid] = sc if eid not in best_min else min(best_min[eid], sc)
            log_sums[eid] = log_sums.get(eid, 0.0) + math.log(max(sc, 1e-6))

    for eid, st in stats.items():
        if st["matches"] > 0:
            if aggregation == "max":
                val = best_max[eid]
            elif aggregation == "min":
                val = best_min[eid]
            elif aggregation == "sum":
                val = st["total_score"]
            elif aggregation == "geomean":
                val = math.exp(log_sums[eid] / st["matches"])
            else:
                val = st["total_score"] / st["matches"]
            st["rating"] = round(val, decimals)
        else:
            st["rating"] = 0.0

    return _finalize_rows(
        list(stats.values()),
        extra_columns=extra_columns,
        higher_is_better=higher_is_better,
        decimals=decimals,
    )


def compute_scenario_relative_score(
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    formula: str = "cost_log2",
    scoring_params: Optional[Dict[str, Any]] = None,
    expected_scenarios: Optional[List[str]] = None,
    anchor_scenario_bests: Optional[Dict[str, float]] = None,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: int = 2,
) -> List[Dict[str, Any]]:
    """Cross-submission field-relative scoring per scenario (e.g. Episode 10 Battle campaign).

    Formulas:
    - `cost_log2`: `max(floor_score, max_score - penalty_per_doubling * log2(cost / best_cost))`
      (defaults: floor=20, max=100, penalty_per_doubling=25, metric_key='cost', lower_is_better=True)
    - `ratio`: `max_score * best / val` (if lower_is_better) else `max_score * val / best`
    - `minmax`: linear 0..100 normalization across all passing entries per scenario

    On Player Track, `anchor_scenario_bests` holds the fixed Official Admin Benchmark best value
    per scenario so players are evaluated on the exact same calibrated scale as Admin reference lines
    (and beating the best official model cleanly earns > 100!).
    """
    params = scoring_params or {}
    metric_key = str(params.get("metric_key") or "cost")
    pass_key = str(params.get("pass_key") or "passed")
    metric_higher_is_better = bool(params.get("metric_higher_is_better", False))
    floor_score = float(params.get("floor_score", 20.0))
    max_score = float(params.get("max_score", 100.0))
    penalty_per_doubling = float(params.get("penalty_per_doubling", 25.0))
    cap_at_max = bool(params.get("cap_at_max", False))

    stats = {eid: _init_stat(eid, m, default_rating=0.0) for eid, m in entity_meta.items()}
    # Per (entity_id, scenario_key) -> best passing metric value
    best_by_entity_sc: Dict[Tuple[Any, str], float] = {}
    seen_scenarios: List[str] = []

    for m in matches:
        sc_key = str(m.get("map_name") or "default")
        if sc_key not in seen_scenarios:
            seen_scenarios.append(sc_key)
        for p in m.get("participants") or []:
            eid = p["entity_id"]
            if eid not in stats:
                continue
            st = stats[eid]
            pstats = p.get("stats") or {}
            st["matches"] += 1
            st["total_score"] += float(p.get("score", 0.0))
            st["total_kills"] += int(pstats.get("kills", 0))
            _accumulate_extra(st, pstats, extra_columns or [])
            if p.get("is_winner"):
                st["wins"] += 1
            elif p.get("is_draw"):
                st["draws"] += 1
            else:
                st["losses"] += 1

            passed = bool(pstats.get(pass_key)) if pass_key in pstats else bool(p.get("is_winner"))
            if not passed:
                continue
            raw_val = pstats.get(metric_key, p.get("score"))
            if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool) or not math.isfinite(raw_val):
                continue
            val = float(raw_val)
            if not metric_higher_is_better and val <= 0:
                continue
            key = (eid, sc_key)
            if key not in best_by_entity_sc:
                best_by_entity_sc[key] = val
            else:
                if metric_higher_is_better:
                    best_by_entity_sc[key] = max(best_by_entity_sc[key], val)
                else:
                    best_by_entity_sc[key] = min(best_by_entity_sc[key], val)

    denom_scenarios = list(expected_scenarios) if expected_scenarios else seen_scenarios
    if not denom_scenarios:
        denom_scenarios = ["default"]

    # Compute per-scenario reference best (and worst for minmax)
    anchor_bests = anchor_scenario_bests or {}
    sc_best: Dict[str, float] = {}
    sc_worst: Dict[str, float] = {}
    for sc in set(denom_scenarios) | set(seen_scenarios):
        vals = [v for (eid, s), v in best_by_entity_sc.items() if s == sc]
        if sc in anchor_bests and math.isfinite(anchor_bests[sc]):
            sc_best[sc] = float(anchor_bests[sc])
        elif vals:
            sc_best[sc] = max(vals) if metric_higher_is_better else min(vals)
        if vals:
            sc_worst[sc] = min(vals) if metric_higher_is_better else max(vals)

    for eid, st in stats.items():
        if st["matches"] == 0:
            st["rating"] = 0.0
            continue
        sc_scores: Dict[str, float] = {}
        total_pts = 0.0
        for sc in denom_scenarios:
            val = best_by_entity_sc.get((eid, sc))
            if val is None or sc not in sc_best:
                sc_scores[sc] = 0.0
                continue
            best = sc_best[sc]
            if formula == "ratio":
                if metric_higher_is_better:
                    s_pts = max_score * (val / max(best, 1e-9))
                else:
                    s_pts = max_score * (best / max(val, 1e-9))
            elif formula == "minmax":
                worst = sc_worst.get(sc, best)
                if abs(best - worst) < 1e-9:
                    s_pts = max_score
                elif metric_higher_is_better:
                    s_pts = max_score * (val - worst) / (best - worst)
                else:
                    s_pts = max_score * (worst - val) / (worst - best)
            else:
                # cost_log2 (exact Episode 10 Battle formula)
                ratio = (best / max(val, 1e-9)) if metric_higher_is_better else (val / max(best, 1e-9))
                s_pts = max(floor_score, max_score - penalty_per_doubling * math.log2(max(ratio, 1e-9)))
            if cap_at_max:
                s_pts = min(max_score, s_pts)
            s_pts = round(s_pts, 2)
            sc_scores[sc] = s_pts
            total_pts += s_pts
        st["rating"] = round(total_pts / len(denom_scenarios), decimals)
        st["scenario_scores"] = sc_scores

    return _finalize_rows(
        list(stats.values()),
        extra_columns=extra_columns,
        higher_is_better=True,
        decimals=decimals,
    )


def extract_scenario_bests(
    matches: List[Dict[str, Any]],
    *,
    scoring_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, float]:
    """Extract per-scenario best passing metric across a set of matches (used to anchor Player Track)."""
    params = scoring_params or {}
    metric_key = str(params.get("metric_key") or "cost")
    pass_key = str(params.get("pass_key") or "passed")
    metric_higher_is_better = bool(params.get("metric_higher_is_better", False))

    bests: Dict[str, float] = {}
    for m in matches:
        sc_key = str(m.get("map_name") or "default")
        for p in m.get("participants") or []:
            pstats = p.get("stats") or {}
            passed = bool(pstats.get(pass_key)) if pass_key in pstats else bool(p.get("is_winner"))
            if not passed:
                continue
            raw_val = pstats.get(metric_key, p.get("score"))
            if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool) or not math.isfinite(raw_val):
                continue
            val = float(raw_val)
            if not metric_higher_is_better and val <= 0:
                continue
            if sc_key not in bests:
                bests[sc_key] = val
            else:
                bests[sc_key] = max(bests[sc_key], val) if metric_higher_is_better else min(bests[sc_key], val)
    return bests


def compute_composite_leaderboard(
    mode_leaderboards: Dict[str, List[Dict[str, Any]]],
    weights: Dict[str, float],
    *,
    strategy: str = "weighted_average",
    mode_directions: Optional[Dict[str, bool]] = None,
    higher_is_better: bool = True,
    decimals: int = 1,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Combine multiple mode leaderboards into an overall weighted ranking.

    Strategies:
    - weighted_average / weighted_rating: weighted mean of played mode ratings (same scale, e.g. Elo/BT)
    - weighted_sum: weighted sum across modes (ideal for multi-stage solo/engineering point totals)
    - normalized_percentile: linearly normalizes each mode's active entries to 0..100 respecting
      per-mode `higher_is_better`, then takes weighted average (works across ANY mixed units!)
    """
    mode_directions = mode_directions or {}
    norm_maps: Dict[str, Dict[Any, float]] = {}

    if strategy == "normalized_percentile":
        for mkey, rows in mode_leaderboards.items():
            active_rows = [r for r in rows if r.get("matches", 0) > 0]
            if not active_rows:
                norm_maps[mkey] = {}
                continue
            vals = [float(r["rating"]) for r in active_rows]
            vmin, vmax = min(vals), max(vals)
            hib = mode_directions.get(mkey, True)
            mp: Dict[Any, float] = {}
            for r in active_rows:
                if abs(vmax - vmin) < 1e-9:
                    mp[r["entity_id"]] = 100.0
                else:
                    frac = (float(r["rating"]) - vmin) / (vmax - vmin)
                    mp[r["entity_id"]] = (frac if hib else (1.0 - frac)) * 100.0
            norm_maps[mkey] = mp

    combined: Dict[Any, Dict[str, Any]] = {}
    for mode_key, rows in mode_leaderboards.items():
        w = float(weights.get(mode_key, 0.0))
        if w <= 0:
            continue
        for row in rows:
            eid = row["entity_id"]
            if eid not in combined:
                combined[eid] = {
                    **row,
                    "matches": 0,
                    "wins": 0,
                    "draws": 0,
                    "losses": 0,
                    "total_score": 0.0,
                    "total_kills": 0,
                    "rating": 0.0,
                    "ci_low": None,
                    "ci_high": None,
                    "extra_metrics": {},
                    "_extra_acc": {},
                    "sub_ratings": {},
                    "_w_sum": 0.0,
                    "_r_sum": 0.0,
                }
            c = combined[eid]
            c["matches"] += row["matches"]
            c["wins"] += row["wins"]
            c["draws"] += row["draws"]
            c["losses"] += row["losses"]
            c["total_score"] += row.get("total_score", 0.0)
            c["total_kills"] += row.get("total_kills", 0)
            if row.get("matches", 0) > 0:
                _accumulate_extra(c, row.get("extra_metrics") or {}, extra_columns or [])
            c["sub_ratings"][mode_key] = {
                "rating": row["rating"],
                "matches": row["matches"],
                "win_rate": row["win_rate"],
            }
            if row["matches"] > 0:
                val = norm_maps[mode_key].get(eid, 0.0) if strategy == "normalized_percentile" else float(row["rating"])
                c["_w_sum"] += w
                c["_r_sum"] += w * val

    out = []
    for c in combined.values():
        w_sum = c.pop("_w_sum")
        r_sum = c.pop("_r_sum")
        if w_sum > 0:
            c["rating"] = round(r_sum if strategy == "weighted_sum" else (r_sum / w_sum), decimals)
        else:
            c["rating"] = 0.0 if strategy in ("weighted_sum", "normalized_percentile") else 1500.0
        out.append(c)

    eff_hib = True if strategy == "normalized_percentile" else higher_is_better
    return _finalize_rows(out, extra_columns=extra_columns, higher_is_better=eff_hib, decimals=decimals)


def merge_player_and_reference_rows(
    player_rows: List[Dict[str, Any]],
    reference_rows: List[Dict[str, Any]],
    *,
    higher_is_better: bool = True,
) -> List[Dict[str, Any]]:
    """Combine Player rows and Official Admin Benchmark reference rows into one unified,
    clearly tagged leaderboard sorted by rating (respecting `higher_is_better`).

    Assigns:
    - `rank`: combined position (players + official reference lines together)
    - `player_rank`: rank among players only (`None` for official reference rows)
    """
    merged: List[Dict[str, Any]] = []
    for r in player_rows:
        merged.append({**r, "is_reference": False, "row_key": f"char:{r['entity_id']}"})
    for ref in reference_rows:
        merged.append({**ref, "is_reference": True, "row_key": f"bench:{ref['entity_id']}"})

    def _sort_key(r: Dict[str, Any]):
        played = 1 if r.get("matches", 0) > 0 else 0
        rating = float(r.get("rating", 0.0))
        signed_rating = rating if higher_is_better else -rating
        # Played entries always rank ahead of 0-match unrated entries; among ties, wins break ties
        return (played, signed_rating, r.get("wins", 0), -r.get("losses", 0), 1 if r["is_reference"] else 0)

    merged.sort(key=_sort_key, reverse=True)
    p_rank = 0
    for idx, r in enumerate(merged, start=1):
        r["rank"] = idx
        if not r["is_reference"]:
            p_rank += 1
            r["player_rank"] = p_rank
        else:
            r["player_rank"] = None
    return merged


def _finalize_rows(
    rows: List[Dict[str, Any]],
    *,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    higher_is_better: bool = True,
    decimals: int = 1,
) -> List[Dict[str, Any]]:
    for r in rows:
        if "_extra_acc" in r:
            _finalize_extra(r, extra_columns or [])
        m = r["matches"]
        r["rating"] = int(round(float(r["rating"]))) if decimals == 0 else round(float(r["rating"]), decimals)
        r["win_rate"] = round((r["wins"] + 0.5 * r["draws"]) / m * 100.0, 1) if m > 0 else 0.0
        r["avg_score"] = round(r["total_score"] / m, 2) if m > 0 else 0.0

    def _key(r: Dict[str, Any]):
        played = 1 if r["matches"] > 0 else 0
        rv = float(r["rating"])
        signed = rv if higher_is_better else -rv
        return (played, signed, r["wins"], -r["losses"])

    rows.sort(key=_key, reverse=True)
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx
    return rows


def run_rating_engine(
    engine_name: str,
    matches: List[Dict[str, Any]],
    entity_meta: Dict[Any, Dict[str, Any]],
    *,
    higher_is_better: Optional[bool] = None,
    extra_columns: Optional[List[Dict[str, Any]]] = None,
    decimals: Optional[int] = None,
    anchor_ratings: Optional[Dict[Any, float]] = None,
    mode_cfg: Optional[Dict[str, Any]] = None,
    anchor_scenario_bests: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    hib = default_higher_is_better(engine_name) if higher_is_better is None else bool(higher_is_better)
    dec = (2 if is_numeric_engine(engine_name) else 1) if decimals is None else int(decimals)

    if engine_name in RELATIVE_ENGINES:
        formula = engine_name.replace("scenario_relative_", "")
        mc = mode_cfg or {}
        raw_sc = mc.get("scenarios") or mc.get("maps") or []
        exp_sc = [s["key"] if isinstance(s, dict) else str(s) for s in raw_sc]
        return compute_scenario_relative_score(
            matches,
            entity_meta,
            formula=formula,
            scoring_params=mc.get("scoring_params") or {},
            expected_scenarios=exp_sc or None,
            anchor_scenario_bests=anchor_scenario_bests,
            extra_columns=extra_columns,
            decimals=dec,
        )

    if engine_name == "elo":
        return compute_elo(matches, entity_meta, is_ffa=False, extra_columns=extra_columns, decimals=dec)
    if engine_name == "ffa_elo":
        return compute_elo(matches, entity_meta, is_ffa=True, extra_columns=extra_columns, decimals=dec)
    if engine_name == "win_rate":
        return compute_win_rate(matches, entity_meta, extra_columns=extra_columns, decimals=dec)
    if engine_name == "bradley_terry":
        return compute_bradley_terry(matches, entity_meta, use_scores=False, extra_columns=extra_columns, decimals=dec)
    if engine_name == "bradley_terry_ffa":
        return compute_bradley_terry(matches, entity_meta, use_scores=True, extra_columns=extra_columns, decimals=dec)
    if engine_name == "anchored_bradley_terry":
        return compute_anchored_bradley_terry(
            matches, entity_meta, anchor_ratings or {}, use_scores=False, extra_columns=extra_columns, decimals=dec
        )
    if engine_name == "anchored_bradley_terry_ffa":
        return compute_anchored_bradley_terry(
            matches, entity_meta, anchor_ratings or {}, use_scores=True, extra_columns=extra_columns, decimals=dec
        )
    if engine_name in ("numeric_score", "numeric_score_mean"):
        return compute_numeric_score(
            matches, entity_meta, aggregation="mean", higher_is_better=hib, extra_columns=extra_columns, decimals=dec
        )
    if engine_name == "numeric_score_sum":
        return compute_numeric_score(
            matches, entity_meta, aggregation="sum", higher_is_better=hib, extra_columns=extra_columns, decimals=dec
        )
    if engine_name == "numeric_score_max":
        return compute_numeric_score(
            matches, entity_meta, aggregation="max", higher_is_better=hib, extra_columns=extra_columns, decimals=dec
        )
    if engine_name == "numeric_score_min":
        return compute_numeric_score(
            matches, entity_meta, aggregation="min", higher_is_better=hib, extra_columns=extra_columns, decimals=dec
        )
    if engine_name == "numeric_score_geomean":
        return compute_numeric_score(
            matches, entity_meta, aggregation="geomean", higher_is_better=hib, extra_columns=extra_columns, decimals=dec
        )
    return compute_elo(matches, entity_meta, is_ffa=False, extra_columns=extra_columns, decimals=dec)
