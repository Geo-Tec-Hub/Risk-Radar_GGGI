"""The national index -- FROM THE FINAL OUTPUT since client NOTED-19 (Nov 2026).

See compute_national() for the method. The earlier variable-level national
scaling (NOTED-14) is replaced, because most expert assessments carry H and E
rather than raw figures. What follows is the original NOTED-14 note, kept for
history.

The national index (SRS v2.3 section 2.2, FR-4.3b, FR-4.3c) -- client request
NOTED-14, Nov 2026, once data entry was complete.

A division carries TWO indexes. The provincial one (engine/vulnerability.py) is
the headline and is never touched here. The national one is computed the same
way with one difference -- every min-max is taken across ALL the divisions of
the scope, nationally, instead of within one province:

    1. each variable is min-max scaled across every division, in every province
       whose profile carries it, that holds a value for it (national bounds);
    2. H and E are the weighted sums with EACH PROVINCE'S OWN weights (profiles
       are per province; nothing is re-weighted);
    3. the product H x E is min-max rescaled across every scored division of
       the scope in the country.

So a national 0.8 means "high for Sri Lanka" and is comparable across provinces;
a provincial 0.8 means "high for this province". They are stored side by side
(vulnerability_result.index_scope) and never mixed.

ALL PROVINCES AT ONCE, NEVER PROVINCE BY PROVINCE (FR-4.3b). A scope (sector /
subsector / hazard) gets a national index only when EVERY province that has an
active profile for it can compute. Otherwise the scope is refused and the
refusal names the provinces holding it, rather than publishing a "national"
scale that silently covers part of the country. A division with no value for a
weighted variable is unassessed, as on the provincial map -- absent is not zero.

Official (data) track only. The expert and community tracks are scored one
division at a time against the official ranges; they have no national form.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

import asyncpg

from app.engine.vulnerability import _rescale, product_bounds


@dataclass
class NationalRefusal:
    scope: str
    reason: str
    provinces: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        p = (": " + ", ".join(self.provinces)) if self.provinces else ""
        return "%s national index not computed - %s%s" % (self.scope, self.reason, p)


@dataclass
class NationalResult:
    scope: str
    rows: int
    provinces: int
    unassessed: int
    bound_min: float
    bound_max: float


async def national_scopes(conn) -> list[dict]:
    """Every (sector, subsector, hazard) that has an active profile anywhere."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT vp.sector_id, vp.subsector_id, vp.hazard_type_id,
               s.code AS sector, ss.code AS subsector, h.code AS hazard
          FROM vulnerability_profile vp
          JOIN sector s ON s.id = vp.sector_id
          LEFT JOIN subsector ss ON ss.id = vp.subsector_id
          JOIN hazard_type h ON h.id = vp.hazard_type_id
         WHERE vp.is_active
         ORDER BY s.code, ss.code NULLS FIRST, h.code
        """)
    return [dict(r) for r in rows]


def _scope_name(sc: dict) -> str:
    return "%s%s / %s" % (sc["sector"], ("/" + sc["subsector"]) if sc["subsector"] else "",
                          sc["hazard"])


BASES = ("data", "expert", "final")      # Official, Expert, Final national maps
_BASE_LABEL = {"data": "Official", "expert": "Expert", "final": "Final"}


async def national_overrides(conn, sc: dict, year_start: int, year_end: int
                             ) -> dict[int, dict]:
    """division id -> {value, note} of the administrator's national H x E for
    this scope and period. Empty when the table does not exist yet."""
    try:
        rows = await conn.fetch(
            """SELECT ds_division_id, raw_product, note FROM national_override
                WHERE sector_id = $1 AND subsector_id IS NOT DISTINCT FROM $2
                  AND hazard_type_id = $3 AND year_start = $4 AND year_end = $5""",
            sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], year_start, year_end)
    except asyncpg.UndefinedTableError:
        return {}
    return {r["ds_division_id"]: {"value": float(r["raw_product"]), "note": r["note"]}
            for r in rows}


async def expert_values(conn, sc: dict, year_start: int, year_end: int) -> dict[int, dict]:
    """division id -> {value, count, province_id}: the mean over the experts who
    entered a national H x E for it, one vote each. Empty before the table exists."""
    try:
        rows = await conn.fetch(
            """SELECT c.ds_division_id, avg(c.value)::float8 AS value, count(*)::int AS n,
                      d.province_id
                 FROM (SELECT DISTINCT ON (ds_division_id, user_id) ds_division_id, value
                         FROM national_expert_entry
                        WHERE sector_id = $1 AND subsector_id IS NOT DISTINCT FROM $2
                          AND hazard_type_id = $3 AND year_start = $4 AND year_end = $5
                          AND undone_at IS NULL
                        ORDER BY ds_division_id, user_id, id DESC) c
                 JOIN ds_division d ON d.id = c.ds_division_id
                GROUP BY c.ds_division_id, d.province_id""",
            sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], year_start, year_end)
    except asyncpg.UndefinedTableError:
        return {}
    return {r["ds_division_id"]: {"value": r["value"], "count": r["n"],
                                  "province_id": r["province_id"]} for r in rows}


async def compute_national(conn, sc: dict, year_start: int, year_end: int,
                           basis: str = "final") -> NationalResult | NationalRefusal:
    """National index for one scope, on one basis (client NOTED-19 item 5 and
    NOTED-20: official, expert and final national maps).

    Each province's PROVINCIAL results are the input; each division's H and E are
    taken as they are and H x E is min-max rescaled across every scored division
    in the country. Variables are NOT re-scaled nationally: experts largely
    entered H and E directly, so there are no figures to rescale.

      data    the official track. Every province with a profile must have an
              official map, otherwise the scope is refused.
      expert  the expert track. Divisions without an expert score are simply not
              on this map; refused only if nobody has any.
      final   per division: the expert score where there is one, otherwise the
              official one. Refused if a province has neither anywhere.

    On expert and final, the mean of the experts' own national H x E replaces the
    calculated one, and puts a division on the map that has no provincial score
    (its H and E are then empty). An administrator's H x E replaces either.

    Stored with source = basis ('final' is its own value of source_type) and
    method.track per division, so the panel can explain a final score."""
    name = _scope_name(sc)
    profiles = await conn.fetch(
        """
        SELECT vp.id, vp.code, vp.province_id, p.name AS province, vp.sector_id,
               vp.subsector_id, vp.hazard_type_id
          FROM vulnerability_profile vp JOIN province p ON p.id = vp.province_id
         WHERE vp.is_active AND vp.sector_id = $1
           AND vp.subsector_id IS NOT DISTINCT FROM $2 AND vp.hazard_type_id = $3
         ORDER BY p.name
        """, sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"])
    if not profiles:
        return NationalRefusal(name, "no active profile")

    async def provincial(pid: int, track: str):
        return await conn.fetch(
            """SELECT ds_division_id, hazard_index, exposure_index, method
                 FROM vulnerability_result
                WHERE profile_id = $1 AND source = $2::source_type
                  AND index_scope = 'provincial'
                  AND year_start = $3 AND year_end = $4""",
            pid, track, year_start, year_end)

    rows: list[tuple] = []          # (profile, division id, h, e, product, absent, track)
    used: dict[str, str] = {}
    missing: list[str] = []
    entered = (await expert_values(conn, sc, year_start, year_end)
               if basis in ("expert", "final") else {})
    for p in profiles:
        by_div: dict[int, tuple] = {}
        if basis in ("expert", "final"):
            for r in await provincial(p["id"], "expert"):
                by_div[r["ds_division_id"]] = (r, "expert")
        if basis in ("data", "final"):
            for r in await provincial(p["id"], "data"):
                by_div.setdefault(r["ds_division_id"], (r, "data"))
        # Divisions scored only by their experts' national value.
        only_entered = [(p, d, None, None, x["value"], False, "expert")
                        for d, x in entered.items()
                        if x["province_id"] == p["province_id"] and d not in by_div]
        rows += only_entered
        if only_entered:
            used[p["province"]] = _BASE_LABEL["expert"]
        if not by_div and not only_entered:
            missing.append(p["province"])
            continue
        tracks = {t for _, t in by_div.values()} | ({"expert"} if only_entered else set())
        used[p["province"]] = " + ".join(_BASE_LABEL[t] for t in ("expert", "data") if t in tracks)
        for d, (r, t) in by_div.items():
            m = r["method"]
            m = json.loads(m) if isinstance(m, str) else (m or {})
            h, e = float(r["hazard_index"]), float(r["exposure_index"])
            rows.append((p, d, h, e, h * e, bool(m.get("sector_absent")), t))
    if basis == "data" and missing:
        return NationalRefusal(name, "no official map yet for", missing)
    if basis == "final" and missing:
        return NationalRefusal(name, "no final (expert or official) map yet for", missing)
    if not rows:
        return NationalRefusal(name, "no expert scores yet")

    # EXPERTS' NATIONAL VALUES (client, 31 Dec 2026), then the administrator's.
    if entered:
        rows = [(p, d, h, e, entered[d]["value"] if d in entered else prod,
                 absent and d not in entered, t)
                for (p, d, h, e, prod, absent, t) in rows]

    # ADMINISTRATOR OVERRIDES (client NOTED-22/23 item 4). On the Expert and
    # Final national maps a division's H x E can be set directly; it replaces
    # the provincial product HERE ONLY -- the provincial rows are untouched --
    # and the national rescale below runs over it like any other product.
    overrides: dict[int, dict] = {}
    if basis in ("expert", "final"):
        overrides = await national_overrides(conn, sc, year_start, year_end)
        if overrides:
            rows = [(p, d, h, e, overrides[d]["value"] if d in overrides else prod,
                     absent and d not in overrides, t)
                    for (p, d, h, e, prod, absent, t) in rows]

    keys = list(range(len(rows)))
    lo, hi = product_bounds({k: rows[k][4] for k in keys}, {k: rows[k][5] for k in keys})
    method_base = {
        "model": "provincial H and E (%s); H x E min-max rescaled across every scored "
                 "division nationally" % _BASE_LABEL[basis].lower(),
        "scope": "national",
        "basis": basis,
        "period": "%d-%d" % (year_start, year_end),
        "track_by_province": used,
    }
    out = [(d, p["id"], p["hazard_type_id"], p["sector_id"], p["subsector_id"],
            year_start, year_end, e, h, min(1.0, max(0.0, _rescale(prod, lo, hi))),
            json.dumps({**method_base, "sector_absent": absent, "track": t,
                        **({"national_override": {
                            "value": overrides[d]["value"], "note": overrides[d]["note"],
                            "calculated": None if h is None else h * e}}
                           if d in overrides else {}),
                        **({"national_experts": {
                            "value": entered[d]["value"], "count": entered[d]["count"],
                            "calculated": None if h is None else h * e}}
                           if d in entered else {})}),
            lo, hi, basis)
           for (p, d, h, e, prod, absent, t) in rows]
    async with conn.transaction():
        await conn.execute(
            """DELETE FROM vulnerability_result
                WHERE profile_id = ANY($1::bigint[]) AND index_scope = 'national'
                  AND source = $4::source_type
                  AND year_start IS NOT DISTINCT FROM $2 AND year_end IS NOT DISTINCT FROM $3""",
            [p["id"] for p in profiles], year_start, year_end, basis)
        await conn.executemany(
            """
            INSERT INTO vulnerability_result
                (ds_division_id, profile_id, hazard_type_id, sector_id, subsector_id,
                 source, year_start, year_end, exposure_index, hazard_index,
                 vulnerability_index, method, index_scope, bound_min, bound_max)
            VALUES ($1, $2, $3, $4, $5, $14::source_type, $6, $7, $8, $9, $10, $11::jsonb,
                    'national', $12, $13)
            """, out)
    return NationalResult(name, len(out), len(profiles), 0, lo, hi)


async def clear_national(conn, sc: dict, year_start: int, year_end: int,
                         basis: Optional[str] = None) -> None:
    """A refused scope must not keep a stale national map from an earlier run
    (one basis, or all three when none is given)."""
    await conn.execute(
        """DELETE FROM vulnerability_result vr
             USING vulnerability_profile vp
            WHERE vp.id = vr.profile_id AND vr.index_scope = 'national'
              AND vp.sector_id = $1 AND vp.subsector_id IS NOT DISTINCT FROM $2
              AND vp.hazard_type_id = $3
              AND vr.year_start IS NOT DISTINCT FROM $4
              AND vr.year_end IS NOT DISTINCT FROM $5
              AND ($6::text IS NULL OR vr.source::text = $6)""",
        sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], year_start, year_end, basis)
