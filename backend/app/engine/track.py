"""Expert and community tracks -- one division at a time.

WHY A SECOND, SMALLER ENGINE. The data track scores a whole province at once:
every variable is min-max scaled across the province's divisions and the
product is rescaled again across them. An external expert (or a community
member) does not supply a province. They pick ONE division on the map, one
sector and one hazard, and give their own figures for that profile's hazard and
exposure variables. The score has to come back at once, for that division.

HOW THE ONE DIVISION IS PLACED ON THE PROVINCE'S SCALE. Normalisation stays
provincial (SRS section 2.2) -- the contributed figure is scaled against the
province's own OFFICIAL range for that variable, widened to include the
contributed figure if it falls outside it:

    lo, hi  = min / max of the data-track values in the province, and the
              track value
    norm    = (value - lo) / (hi - lo)          (inverted where higher is better)
    H, E    = weighted sums, weights from the active profile, /100
    V_raw   = H x E
    V       = V_raw min-max rescaled across this track's own divisions in the
              province (client NOTED-13, Nov 2026 -- see rescale_track_profile)

Variables are still scaled on the official ranges, so H and E stay comparable
with the official track; only the final present-exposure rescale is per track.

WHEN THERE IS NO OFFICIAL BASELINE. A province with no loaded data has no range
to scale against. The range then comes from the track's own contributions
across the province; a variable with a single contribution cannot be scaled
(0.5, the engine's neutral rule) and V is left as the raw product rather than
rescaled against nothing. Both cases are written into `method.baseline` so the
panel can say so -- an unmarked fallback would read as a real provincial score.

SEVERAL CONTRIBUTORS -- ONE ASSESSMENT PER PERSON (NOTED-22/23, 18 Dec 2026).
Each person's figures are kept as their own rows (`indicator_value_uniq`
includes user_id). A person counts as a parameter contributor only with a
COMPLETE set -- a figure for every weighted variable of the profile -- entered
after the scope was last Removed on that division. Their own H and E are
computed from their own set, and the track's H and E are the MEAN over all
contributors, parameter and index alike. A partial set (typically shared
drought or cattle variables entered for ANOTHER profile) and figures that
survived a Remove because other profiles share them are not assessments of
this profile and are left out. Before this, each variable was averaged over
whoever had a figure for it, so those leftovers leaked in.

DIRECT INDEX ENTRY (2 Oct 2026). A contributor may instead give just a
Hazard index and a Potential Exposure index (0-1), stored in
`track_index_entry`. Each person uses one way per division/scope/period.
Index entries and complete parameter sets are averaged together, one vote per
person ('mixed'). (From 17 to 18 Dec 2026 any index entry silently dropped
every parameter contributor, which stopped two experts being averaged; the
leftovers that rule was aimed at are now excluded by the two tests above.)
The raw product and the rescale are computed exactly as for parameters --
nobody types them. `method.entry` records 'parameters', 'index' or 'mixed'.

NEVER MIXED WITH THE DATA TRACK. Every query below names its source. The data
engine was also changed to read `source = 'data'` only -- before that, the first
expert entry would have been folded silently into the official score.
"""

from __future__ import annotations

import json
from typing import Optional

from app.engine.vulnerability import check_computable, load_memberships

TRACKS = ("expert", "community")


def _scale(v: float, lo: float, hi: float) -> float:
    if hi == lo:
        return 0.5
    return min(1.0, max(0.0, (v - lo) / (hi - lo)))


async def removal_cutoff(conn, prof, division_id: int, track: str,
                         year_start: int, year_end: int):
    """When this scope was last Removed on this division (None if never).
    Figures older than that were removed for this scope -- they survive only
    because other profiles share the variables -- so they do not count here."""
    return await conn.fetchval(
        """SELECT max(created_at) FROM assessment_history
            WHERE ds_division_id = $1 AND sector_id = $2
              AND subsector_id IS NOT DISTINCT FROM $3 AND hazard_type_id = $4
              AND source = $5::source_type AND year_start = $6 AND year_end = $7
              AND reason = 'before a removal'""",
        division_id, prof["sector_id"], prof["subsector_id"], prof["hazard_type_id"],
        track, year_start, year_end)


async def parameter_sets(conn, prof, division_id: int, track: str, year_start: int,
                         year_end: int, indicator_ids: list[int],
                         exclude_users: set[int] = frozenset()
                         ) -> tuple[dict[int, dict[int, float]], int]:
    """user id -> {indicator id: figure} for every person with a COMPLETE set
    for these variables, entered after the scope's last Remove; and how many
    people hold only a partial or removed set (not counted).

    `exclude_users` are people who assessed the division by index instead."""
    cutoff = await removal_cutoff(conn, prof, division_id, track, year_start, year_end)
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (iv.indicator_id, iv.user_id)
               iv.user_id, iv.indicator_id, iv.raw_value,
               COALESCE(iv.updated_at, iv.created_at) AS at
          FROM indicator_value iv
         WHERE iv.ds_division_id = $1 AND iv.source = $2::source_type
           AND iv.scenario_id IS NULL AND iv.year_start <= $3
           AND iv.indicator_id = ANY($4::bigint[])
         ORDER BY iv.indicator_id, iv.user_id, iv.year_start DESC, iv.id DESC
        """, division_id, track, year_start, indicator_ids)
    by_user: dict[int, dict[int, float]] = {}
    for r in rows:
        if r["user_id"] in exclude_users:
            continue
        if cutoff is not None and r["at"] is not None and r["at"] <= cutoff:
            continue
        by_user.setdefault(r["user_id"], {})[r["indicator_id"]] = float(r["raw_value"])
    need = set(indicator_ids)
    complete = {u: v for u, v in by_user.items() if need <= set(v)}
    seen = {r["user_id"] for r in rows if r["user_id"] not in exclude_users}
    return complete, len(seen) - len(complete)


async def parameter_means(conn, prof, division_id: int, track: str, year_start: int,
                          year_end: int, indicator_ids: list[int]
                          ) -> tuple[dict[int, float], int]:
    """indicator id -> mean of the counted contributors' figures, and how many
    parameter contributors there are -- what the panel and the form show, so
    they describe exactly the figures the score used."""
    idx = await index_entries(conn, prof, division_id, track, year_start)
    sets, _ = await parameter_sets(conn, prof, division_id, track, year_start, year_end,
                                   indicator_ids, {r["user_id"] for r in idx})
    if not sets:
        return {}, 0
    return ({i: sum(s[i] for s in sets.values()) / len(sets) for i in indicator_ids},
            len(sets))


async def _official_range(conn, indicator_id: int, province_id: int,
                          year_start: int) -> Optional[tuple[float, float]]:
    row = await conn.fetchrow(
        """
        SELECT min(raw_value)::float8 AS lo, max(raw_value)::float8 AS hi
          FROM (
            SELECT DISTINCT ON (iv.ds_division_id) iv.raw_value
              FROM indicator_value iv
              JOIN ds_division d ON d.id = iv.ds_division_id
             WHERE iv.indicator_id = $1 AND d.province_id = $2
               AND iv.source = 'data' AND iv.scenario_id IS NULL
               AND iv.year_start <= $3
             ORDER BY iv.ds_division_id, iv.year_start DESC, iv.id DESC
          ) x
        """, indicator_id, province_id, year_start)
    if row is None or row["lo"] is None:
        return None
    return row["lo"], row["hi"]


async def _track_range(conn, indicator_id: int, province_id: int, track: str,
                       year_start: int) -> Optional[tuple[float, float]]:
    row = await conn.fetchrow(
        """
        SELECT min(v)::float8 AS lo, max(v)::float8 AS hi FROM (
            SELECT avg(raw_value) AS v FROM (
                SELECT DISTINCT ON (iv.ds_division_id, iv.user_id)
                       iv.ds_division_id, iv.raw_value
                  FROM indicator_value iv
                  JOIN ds_division d ON d.id = iv.ds_division_id
                 WHERE iv.indicator_id = $1 AND d.province_id = $2
                   AND iv.source = $3::source_type AND iv.year_start <= $4
                 ORDER BY iv.ds_division_id, iv.user_id, iv.year_start DESC, iv.id DESC
            ) l GROUP BY ds_division_id
        ) x
        """, indicator_id, province_id, track, year_start)
    if row is None or row["lo"] is None:
        return None
    return row["lo"], row["hi"]


async def is_withdrawn(conn, prof, division_id: int, track: str,
                       year_start: int, year_end: int) -> bool:
    return bool(await conn.fetchval(
        """SELECT 1 FROM track_withdrawal
            WHERE ds_division_id = $1 AND sector_id = $2
              AND subsector_id IS NOT DISTINCT FROM $3 AND hazard_type_id = $4
              AND source = $5::source_type AND year_start = $6 AND year_end = $7""",
        division_id, prof["sector_id"], prof["subsector_id"], prof["hazard_type_id"],
        track, year_start, year_end))


async def index_entries(conn, prof, division_id: int, track: str,
                        year_start: int) -> list[dict]:
    """Each contributor's latest index entry (H, E) for this profile's scope."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (user_id) user_id, hazard_index, exposure_index
          FROM track_index_entry
         WHERE ds_division_id = $1 AND sector_id = $2
           AND subsector_id IS NOT DISTINCT FROM $3 AND hazard_type_id = $4
           AND source = $5::source_type AND year_start <= $6
         ORDER BY user_id, year_start DESC, id DESC
        """, division_id, prof["sector_id"], prof["subsector_id"],
        prof["hazard_type_id"], track, year_start)
    return [dict(r) for r in rows]


async def compute_track_division(conn, profile_id: int, division_id: int,
                                 track: str, year_start: int, year_end: int) -> dict:
    """Score one division on the expert or community track and store it.

    Returns {'ok': bool, 'reason'?: str, ...}. A division with neither complete
    parameter figures nor an index entry is NOT scored (absent is not zero) and
    any earlier result for it is removed, so the map never shows a stale score."""
    if track not in TRACKS:
        raise ValueError("track must be expert or community")
    prof = await conn.fetchrow(
        """SELECT id, code, province_id, sector_id, subsector_id, hazard_type_id
             FROM vulnerability_profile WHERE id = $1 AND is_active""", profile_id)
    if prof is None:
        return {"ok": False, "reason": "no such active profile"}

    async def _clear():
        await conn.execute(
            """DELETE FROM vulnerability_result
                WHERE ds_division_id = $1 AND profile_id = $2 AND source = $3::source_type
                  AND index_scope = 'provincial'
                  AND year_start IS NOT DISTINCT FROM $4
                  AND year_end IS NOT DISTINCT FROM $5""",
            division_id, profile_id, track, year_start, year_end)

    # Withdrawn from the map (NOTED-14, schema_track_withdrawal_addendum.sql):
    # shared figures may remain for other profiles, so the scope is refused here
    # rather than re-scored from them.
    if await is_withdrawn(conn, prof, division_id, track, year_start, year_end):
        await _clear()
        return {"ok": False, "reason": "this assessment was removed from the %s track"
                % track, "withdrawn": True}

    idx = await index_entries(conn, prof, division_id, track, year_start)

    # ---- the parameter group: one complete set per person ---------------
    members = await load_memberships(conn, profile_id)
    refusal = check_computable(prof["code"], members)
    counted = [m for m in members if m["consensus"] in ("agreed", "contested")]
    ids = [m["indicator_id"] for m in counted]
    sets: dict[int, dict[int, float]] = {}
    not_counted = 0
    if counted and not refusal:
        sets, not_counted = await parameter_sets(
            conn, prof, division_id, track, year_start, year_end, ids,
            {r["user_id"] for r in idx})
    if not sets and not idx:
        await _clear()
        if refusal:
            return {"ok": False, "reason": str(refusal)}
        held = set()
        if counted:
            held = {r["indicator_id"] for r in await conn.fetch(
                """SELECT DISTINCT indicator_id FROM indicator_value
                    WHERE ds_division_id = $1 AND source = $2::source_type
                      AND year_start <= $3 AND indicator_id = ANY($4::bigint[])""",
                division_id, track, year_start, ids)}
        return {"ok": False, "reason": "a value is still needed for every weighted "
                "variable", "missing": sorted(m["code"] for m in counted
                                              if m["indicator_id"] not in held)}

    bounds: dict[str, list[float]] = {}
    official_vars = 0
    sector_absent = False
    per_person: list[tuple[float, float]] = []
    if sets:
        ranges = {}
        for m in counted:
            rng = await _official_range(conn, m["indicator_id"], prof["province_id"], year_start)
            if rng is not None:
                official_vars += 1
            else:
                rng = await _track_range(conn, m["indicator_id"], prof["province_id"],
                                         track, year_start)
            vs = [s_[m["indicator_id"]] for s_ in sets.values()]
            lo = min(vs) if rng is None else min(rng[0], *vs)
            hi = max(vs) if rng is None else max(rng[1], *vs)
            ranges[m["indicator_id"]] = (lo, hi)
            bounds[m["code"]] = [lo, hi]
        for s_ in sets.values():
            hp = ep = 0.0
            for m in counted:
                n = _scale(s_[m["indicator_id"]], *ranges[m["indicator_id"]])
                if m["relationship"] == "higher_is_better":
                    n = 1.0 - n
                if m["domain"] == "hazard":
                    hp += m["weight_pct"] * n / 100.0
                else:
                    ep += m["weight_pct"] * n / 100.0
            per_person.append((min(1.0, max(0.0, hp)), min(1.0, max(0.0, ep))))
        # Same rule as the data engine: the sector is absent only when EVERY
        # exposure figure the contributors gave is exactly zero.
        exposure_members = [m for m in counted if m["domain"] == "exposure"]
        sector_absent = bool(exposure_members) and not idx and all(
            s_[m["indicator_id"]] == 0.0 for s_ in sets.values() for m in exposure_members)

    # ---- combine: every contributor counts once --------------------------
    n_param = len(per_person)
    n_idx = len(idx)
    total = n_param + n_idx
    h = (sum(x for x, _ in per_person) + sum(r["hazard_index"] for r in idx)) / total
    e = (sum(y for _, y in per_person) + sum(r["exposure_index"] for r in idx)) / total
    h, e = min(1.0, max(0.0, h)), min(1.0, max(0.0, e))
    p = h * e
    entry = "mixed" if n_param and n_idx else ("index" if n_idx else "parameters")

    base = await conn.fetchrow(
        """SELECT min(bound_min) AS lo, max(bound_max) AS hi
             FROM vulnerability_result
            WHERE profile_id = $1 AND source = 'data' AND index_scope = 'provincial'
              AND year_start = $2 AND year_end = $3""",
        profile_id, year_start, year_end)
    if base is not None and base["lo"] is not None:
        plo, phi = min(base["lo"], p), max(base["hi"], p)
        v_index = _scale(p, plo, phi)
        if entry == "index":
            baseline = "official"
        else:
            baseline = "official" if official_vars == len(counted) else "partial"
    else:
        plo = phi = None
        v_index = p
        baseline = "none"

    method = {
        "model": "one division on the %s track, scaled against the province's "
                 "official ranges and product bounds" % track,
        "scope": "provincial",
        "track": track,
        "period": "%d-%d" % (year_start, year_end),
        "entry": entry,
        "variables": len(counted) if n_param else 0,
        "variable_bounds": bounds,
        "baseline": baseline,
        "official_variables": official_vars,
        "contributors": total,
        "parameter_contributors": n_param,
        "index_contributors": n_idx,
        "sector_absent": sector_absent,
    }
    if not_counted:
        method["not_counted_parameter_contributors"] = not_counted
        method["note"] = ("figures from %d other account%s were not used: not a complete "
                          "set for this profile, or removed from it"
                          % (not_counted, "" if not_counted == 1 else "s"))
    await _clear()
    await conn.execute(
        """
        INSERT INTO vulnerability_result
            (ds_division_id, profile_id, hazard_type_id, sector_id, subsector_id,
             source, year_start, year_end, exposure_index, hazard_index,
             vulnerability_index, method, index_scope, bound_min, bound_max)
        VALUES ($1, $2, $3, $4, $5, $6::source_type, $7, $8, $9, $10, $11,
                $12::jsonb, 'provincial', $13, $14)
        """, division_id, profile_id, prof["hazard_type_id"], prof["sector_id"],
        prof["subsector_id"], track, year_start, year_end, e, h, v_index,
        json.dumps(method), plo, phi)
    # ONE SCALE PER PROVINCE (QA 10 Oct 2026). Each division used to be
    # rescaled with bounds widened only by its OWN raw product, so Attanagalla
    # read "0.0255 to 0.5462" while a division whose raw product was 0 read
    # "0 to 0.5462" -- two divisions of one map on two different scales.
    # Every track result of this profile and period is now rescaled together.
    bounds_now = await rescale_track_profile(conn, profile_id, track, year_start, year_end)
    if bounds_now is not None:
        plo, phi = bounds_now
        v_index = _scale(p, plo, phi)
    return {"ok": True, "hazardIndex": h, "exposureIndex": e, "rawIndex": p,
            "vulnerabilityIndex": v_index, "baseline": baseline,
            "contributors": total, "entry": entry}


async def rescale_track_profile(conn, profile_id: int, track: str,
                                year_start: int, year_end: int):
    """Put every division of one profile/period/track on the SAME scale.

    OWN-TRACK NORMALISATION (client NOTED-13, Nov 2026). The present exposure
    index of a track is H x E min-max rescaled across THAT TRACK'S OWN divisions
    in the province: the lowest expert product reads 0, the highest 1. It used
    to take the official track's product bounds and only widen them, so the
    expert map inherited the official minimum (almost always 0) and maximum --
    on drought profiles no division reached 0, and where the official maximum
    was higher no division reached 1 (Uva irrigation and goat flood).

    Fallback: fewer than two different products cannot define a range, so the
    official bounds widened by this track's products are used, as before; with
    no official bounds either, the results stay the raw product (None).
    Returns (lo, hi) or None."""
    ext = await conn.fetchrow(
        """SELECT min(p)::float8 AS lo, max(p)::float8 AS hi FROM (
             SELECT CASE WHEN COALESCE((method->>'sector_absent')::boolean, false)
                         -- sector not present: product 0, and it anchors the
                         -- scale (same rule as engine.vulnerability.product_bounds,
                         -- owner, NOTED-22/23 items 3-4)
                         THEN 0.0 ELSE hazard_index * exposure_index END AS p
               FROM vulnerability_result
              WHERE profile_id = $1 AND source = $2::source_type
                AND index_scope = 'provincial'
                AND year_start = $3 AND year_end = $4) x""",
        profile_id, track, year_start, year_end)
    if ext is not None and ext["lo"] is not None and ext["hi"] is not None \
            and ext["hi"] > ext["lo"]:
        lo, hi = float(ext["lo"]), float(ext["hi"])
    else:
        base = await conn.fetchrow(
            """SELECT min(bound_min) AS lo, max(bound_max) AS hi
                 FROM vulnerability_result
                WHERE profile_id = $1 AND source = 'data' AND index_scope = 'provincial'
                  AND year_start = $2 AND year_end = $3""",
            profile_id, year_start, year_end)
        if base is None or base["lo"] is None:
            return None
        lo, hi = float(base["lo"]), float(base["hi"])
        if ext is not None and ext["lo"] is not None:
            lo, hi = min(lo, ext["lo"]), max(hi, ext["hi"])
    await conn.execute(
        """UPDATE vulnerability_result
              SET vulnerability_index = CASE WHEN $6::float8 = $5::float8 THEN 0.5
                    ELSE LEAST(1.0, GREATEST(0.0,
                         (hazard_index * exposure_index - $5::float8) / ($6::float8 - $5::float8)))
                    END,
                  bound_min = $5, bound_max = $6
            WHERE profile_id = $1 AND source = $2::source_type
              AND index_scope = 'provincial'
              AND year_start = $3 AND year_end = $4""",
        profile_id, track, year_start, year_end, lo, hi)
    return lo, hi


async def recompute_track_province(conn, profile_id: int, province_id: int,
                                   year_start: int, year_end: int) -> int:
    """Re-score every division that has contributions on either track -- used
    after the official data are recomputed, because the ranges an expert score
    is scaled against have just moved."""
    n = 0
    for track in TRACKS:
        divs = await conn.fetch(
            """SELECT DISTINCT iv.ds_division_id
                 FROM indicator_value iv
                 JOIN ds_division d ON d.id = iv.ds_division_id
                 JOIN profile_indicator pi ON pi.indicator_id = iv.indicator_id
                                          AND pi.profile_id = $1
                WHERE d.province_id = $2 AND iv.source = $3::source_type
                  -- only divisions with figures entered FOR this period: a
                  -- recompute of an empty period must not carry earlier
                  -- assessments into it (client NOTED-22/23 item 8)
                  AND iv.year_start = $4 AND iv.year_end = $5""",
            profile_id, province_id, track, year_start, year_end)
        # ... and divisions assessed by index only.
        divs = list(divs) + list(await conn.fetch(
            """SELECT DISTINCT t.ds_division_id
                 FROM track_index_entry t
                 JOIN ds_division d ON d.id = t.ds_division_id
                 JOIN vulnerability_profile vp ON vp.id = $1
                WHERE d.province_id = $2 AND t.source = $3::source_type
                  AND t.sector_id = vp.sector_id AND t.hazard_type_id = vp.hazard_type_id
                  AND t.subsector_id IS NOT DISTINCT FROM vp.subsector_id
                  AND t.year_start = $4 AND t.year_end = $5""",
            profile_id, province_id, track, year_start, year_end))
        seen_divs: set[int] = set()
        for d in divs:
            if d["ds_division_id"] in seen_divs:
                continue
            seen_divs.add(d["ds_division_id"])
            r = await compute_track_division(conn, profile_id, d["ds_division_id"],
                                             track, year_start, year_end)
            n += 1 if r.get("ok") else 0
    return n
