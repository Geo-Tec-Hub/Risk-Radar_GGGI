"""
Map export -- PDF (owner request, 27 Sep 2026).

    GET /api/maps/pdf?province=CEN&period=2021-2025&track=data
                     &layers=vulnerability,hazard,exposure
                     [&sector=LIVESTOCK&subsector=POULTRY_FARMING&hazard=flood]

With sector + hazard: the maps of THAT profile (one page per layer asked for) --
the map page's "Export this map". Without: every active profile of the province
that has scores for the period, one page per profile x layer, behind a cover
page with contents -- "Export all maps". Profiles with no scores for the period
are listed on the cover as not included rather than printed as empty maps.

Public, like the map itself: it prints nothing the map does not already show.
The division states come from the SAME function the map calls
(routers/vulnerability.results), so a printed page and the screen cannot
disagree about which divisions are scored, pending or set aside.
"""

from __future__ import annotations

from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.deps import db
from app.maps.layers import LAYERS, RANK_KEY, TITLES, hazard_rank_states, layer_value
from app.routers.vulnerability import results as vulnerability_results

router = APIRouter(prefix="/maps", tags=["maps"])


def _label(sector: str, subsector: Optional[str]) -> str:
    return sector + (" / " + subsector if subsector else "")


@router.get("/pdf")
async def maps_pdf(
    province: str = Query(..., description="province code, e.g. CEN"),
    period: str = Query(..., pattern=r"^\d{4}-\d{4}$"),
    # final = per map, the expert track where it has scores, else official
    # (client NOTED-15: what general users see and print).
    track: str = Query("data", pattern="^(data|expert|community|final)$"),
    layers: str = Query("vulnerability,hazard"),
    sector: Optional[str] = None,
    subsector: Optional[str] = None,
    hazard: Optional[str] = None,
    indexScope: str = Query("provincial", pattern="^(provincial|national)$"),
    pool: asyncpg.Pool = Depends(db),
) -> Response:
    try:
        # Imported here, not at module level: reportlab is a new dependency, and
        # an API started without it must still serve everything else.
        from app.maps.pdf import PageSpec, load_divisions, render, TRACK_LABEL
    except ImportError:
        raise HTTPException(503, "PDF export needs the reportlab package on the "
                                 "server: pip install -r requirements.txt") from None
    wanted = [x.strip().lower() for x in layers.split(",") if x.strip()]
    bad = [x for x in wanted if x not in LAYERS]
    if bad or not wanted:
        raise HTTPException(400, "layers must be a comma list of: %s" % ", ".join(LAYERS))
    single = bool(sector and hazard)
    if indexScope == "national":
        return await _national_pdf(pool, period, track, wanted, sector, subsector, hazard)

    async with pool.acquire() as conn:
        prov = await conn.fetchrow("SELECT id, code, name FROM province WHERE code = $1",
                                   province.upper())
        if prov is None:
            raise HTTPException(404, "no province with code %r" % province)
        profiles = await conn.fetch(
            """
            SELECT vp.id, vp.code, vp.version, s.code AS sector_code, s.name AS sector,
                   ss.code AS subsector_code, ss.name AS subsector,
                   h.code AS hazard_code, h.name AS hazard
              FROM vulnerability_profile vp
              JOIN sector s ON s.id = vp.sector_id
              LEFT JOIN subsector ss ON ss.id = vp.subsector_id
              JOIN hazard_type h ON h.id = vp.hazard_type_id
             WHERE vp.is_active AND vp.province_id = $1
               AND ($2::text IS NULL OR s.code = $2)
               AND ($2::text IS NULL OR COALESCE(ss.code, '-') = COALESCE($3, '-'))
               AND ($4::text IS NULL OR h.code = $4)
             ORDER BY s.name, ss.name NULLS FIRST, h.name
            """, prov["id"], sector.upper() if single else None,
            subsector.upper() if single and subsector else None,
            hazard.lower() if single else None)
        hazard_only = wanted == ["hazard"] and bool(hazard)
        hz_row = None
        if hazard_only:
            # The hazard map does not depend on a sector profile (NOTED-10).
            hz_row = await conn.fetchrow("SELECT code, name FROM hazard_type WHERE code = $1",
                                         hazard.lower())
            if hz_row is None:
                raise HTTPException(404, "no hazard %r" % hazard)
        elif not profiles:
            raise HTTPException(404, "no active profile for that selection")
        divisions = await load_divisions(conn, prov["id"])

    pages: list[PageSpec] = []
    contents: list[tuple[str, int]] = []
    excluded: list[str] = []
    next_page = 1 if single else 2
    track_line = "%s Province  |  %s  |  %s track" % (prov["name"], period,
                                                    TRACK_LABEL.get(track, track))

    # HAZARD pages (client NOTED-10): the hazard map is the province's own
    # hazard rank map -- the same for every sector -- so it carries no sector in
    # its title and the atlas prints it ONCE per hazard, not once per profile.
    hazard_names: dict[str, str] = {}
    if hz_row is not None:
        hazard_names[hz_row["code"]] = hz_row["name"]
        profiles = []
    for p in profiles:
        hazard_names.setdefault(p["hazard_code"], p["hazard"])
    if "hazard" in wanted:
        codes = [d.code for d in divisions]
        for hz, hz_name in hazard_names.items():
            spec = PageSpec(
                layer="hazard",
                title="Hazard - %s" % hz_name,
                subtitle="%s Province  |  hazard map supplied for the province" % prov["name"],
                profile_line="Overall %s hazard rank of each DS division, 1 (lowest) to 4 "
                             "(highest). Not sector-specific." % hz_name.lower(),
                province=prov["name"])
            spec.states = hazard_rank_states(codes, hz)
            if not any(s == "assessed" for s, _ in spec.states.values()):
                excluded.append("hazard map - %s" % hz_name)
                continue
            if single and len(wanted) == 1:
                pages.append(spec)
                break
            contents.append(("Hazard - %s" % hz_name, "H %d" % next_page))
            pages.append(spec)
            next_page += 1
    profile_layers = [l for l in wanted if l != "hazard"]

    for p in profiles if profile_layers else []:
        used = "expert" if track == "final" else track
        units = await vulnerability_results(
            province=prov["code"], sector=p["sector_code"], hazard=p["hazard_code"],
            period=period, subsector=p["subsector_code"], indexScope="provincial",
            track=used, pool=pool)
        if track == "final" and not any(u.state in ("assessed", "not_applicable") for u in units):
            used = "data"
            units = await vulnerability_results(
                province=prov["code"], sector=p["sector_code"], hazard=p["hazard_code"],
                period=period, subsector=p["subsector_code"], indexScope="provincial",
                track=used, pool=pool)
        if not single and not any(u.state in ("assessed", "not_applicable") for u in units):
            excluded.append(p["code"])
            continue
        what = _label(p["sector"], p["subsector"])
        # One contents line per PROFILE, naming the page of each layer -- one
        # line per page ran 99 lines for Central and overflowed the cover.
        contents.append(("%s - %s" % (what, p["hazard"]),
                         "  ".join("%s %d" % (TITLES[l][0], next_page + i)
                                   for i, l in enumerate(profile_layers))))
        for layer in profile_layers:
            spec = PageSpec(
                layer=layer,
                title="%s - %s - %s" % (TITLES[layer], what, p["hazard"]),
                subtitle="%s Province  |  %s  |  %s track" % (
                    prov["name"], period, TRACK_LABEL.get(used, used)),
                profile_line="Profile %s (version %d)  |  %s index of each DS division"
                             % (p["code"], p["version"], TITLES[layer].lower()),
                province=prov["name"])
            for u in units:
                spec.states[u.dsCode] = layer_value(u.state, u.value, u.hazardIndex,
                                                    u.exposureIndex, layer)
            pages.append(spec)
            next_page += 1

    if not pages and wanted == ["hazard"]:
        raise HTTPException(404, "no hazard map has been supplied for %s yet" % prov["name"])
    if not pages:
        raise HTTPException(404, "no profile of %s has scores for %s yet - recompute "
                                 "the province first" % (prov["name"], period))

    cover = None
    if not single and not hazard_only:
        cover = dict(
            title="Climatica map atlas - %s Province" % prov["name"],
            lines=["Period %s  |  %s track  |  layers: %s"
                   % (period, TRACK_LABEL.get(track, track),
                      ", ".join(TITLES[x] for x in wanted)),
                   "%d map page(s). Hazard maps are printed once per hazard (they "
                   "are the same for every sector); every other page is one sector "
                   "profile and one layer." % len(pages),
                   "Scores are provincial indexes: relative to %s Province, not "
                   "comparable across provinces." % prov["name"],
                   "Contents give the page of each layer: P = present exposure, "
                   "H = hazard, S = sector index."],
            contents=contents, excluded=excluded)
    body = render(pages, divisions, cover=cover)

    if hz_row is not None:
        name = "Climatica_hazard_%s_%s.pdf" % (hz_row["code"], prov["code"])
    elif single:
        p = profiles[0]
        name = "Climatica_%s_%s_%s.pdf" % (p["code"], "-".join(wanted), period)
    else:
        name = "Climatica_%s_all-maps_%s_%s.pdf" % (prov["name"].replace(" ", ""), track, period)
    return Response(content=body, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})


async def _national_pdf(pool, period: str, track: str, wanted: list[str],
                        sector: Optional[str], subsector: Optional[str],
                        hazard: Optional[str]) -> Response:
    """The national map on screen as one page, or with no sector/hazard the
    national map SERIES -- every national scope with scores, one page each,
    behind a cover (client NOTED-22/23 item 6, NOTED-24 item 3.1).

    With "hazard" among the layers the series opens with the whole-country
    drought, flood and landslide hazard maps (client request, 31 Dec 2026).
    layers=hazard alone prints only those, or just one when `hazard` is given:
    a hazard map belongs to no sector, track or period (NOTED-10).

    Each page comes from the SAME function the national map calls
    (routers/vulnerability.results), so a withheld scope is left out here too
    and labelled provinces print as not assessed / not applicable."""
    from app.engine.national import national_scopes
    from app.maps.pdf import TRACK_LABEL, PageSpec, load_divisions, render
    hazard_only = wanted == ["hazard"]
    if track == "community" and not hazard_only:
        raise HTTPException(400, "there is no national map for the community track")
    single = bool(sector and hazard) and not hazard_only
    if (sector or hazard) and not single and not hazard_only:
        raise HTTPException(400, "the national map PDF is one sector and hazard (give "
                                 "both), or the whole series (give neither)")
    async with pool.acquire() as conn:
        divisions = await load_divisions(conn, None)
        hazards = []
        if "hazard" in wanted and not single:
            hazards = [h for h in await conn.fetch("SELECT code, name FROM hazard_type ORDER BY name")
                       if h["code"] in RANK_KEY
                       and (not hazard or h["code"] == hazard.lower())]
            if hazard and not hazards:
                raise HTTPException(404, "no hazard %r" % hazard)
        if hazard_only:
            scopes = []
        elif single:
            scopes = [dict(sector=sector.upper(), subsector=subsector.upper() if subsector
                           else None, hazard=hazard.lower())]
        else:
            scopes = [dict(sector=r["sector"], subsector=r["subsector"], hazard=r["hazard"])
                      for r in await national_scopes(conn)]
        for sc in scopes:
            names = await conn.fetchrow(
                """SELECT s.name AS sector, ss.name AS subsector, h.name AS hazard
                     FROM sector s LEFT JOIN subsector ss ON ss.sector_id = s.id AND ss.code = $2
                     JOIN hazard_type h ON h.code = $3 WHERE s.code = $1""",
                sc["sector"], sc["subsector"], sc["hazard"])
            sc["what"] = _label(names["sector"], names["subsector"]) if names else sc["sector"]
            sc["hz"] = names["hazard"] if names else sc["hazard"]

    one_page = single or (hazard_only and bool(hazard))
    pages, contents, excluded = [], [], []
    for h in hazards:
        spec = PageSpec(
            layer="hazard",
            title="Hazard - %s (national)" % h["name"],
            subtitle="Sri Lanka  |  hazard maps supplied for the provinces",
            profile_line="Overall %s hazard rank of each DS division, 1 (lowest) to 4 "
                         "(highest). Not sector-specific." % h["name"].lower(),
            province="Sri Lanka", scope="national")
        spec.states = hazard_rank_states([d.code for d in divisions], h["code"])
        if not any(s == "assessed" for s, _ in spec.states.values()):
            excluded.append("hazard map - %s" % h["name"])
            continue
        contents.append(("Hazard - %s" % h["name"], "H %d" % (len(pages) + 2)))
        pages.append(spec)
    n_hazard = len(pages)
    for sc in scopes:
        try:
            units = await vulnerability_results(
                province="ALL", sector=sc["sector"], hazard=sc["hazard"], period=period,
                subsector=sc["subsector"], indexScope="national", track=track, pool=pool)
        except HTTPException as e:
            if single:
                raise
            excluded.append("%s - %s (%s)" % (sc["what"], sc["hz"],
                                              "withheld" if e.status_code == 409 else "no map"))
            continue
        if not single and not any(u.state in ("assessed", "not_applicable") for u in units):
            excluded.append("%s - %s" % (sc["what"], sc["hz"]))
            continue
        spec = PageSpec(
            layer="vulnerability",
            title="%s - %s - %s (national)" % (TITLES["vulnerability"], sc["what"], sc["hz"]),
            subtitle="Sri Lanka  |  %s  |  %s national map" % (period, TRACK_LABEL.get(track, track)),
            profile_line="National index: %s of each DS division, rescaled across the country"
                         % TITLES["vulnerability"].lower(),
            province="Sri Lanka", scope="national")
        # Every division of the country is on the page, so the coverage count is
        # out of all of them: a province with no profile counts as not assessed.
        spec.states = {d.code: ("unassessed", None) for d in divisions}
        for u in units:
            spec.states[u.dsCode] = layer_value(u.state, u.value, u.hazardIndex,
                                                u.exposureIndex, "vulnerability")
        contents.append(("%s - %s" % (sc["what"], sc["hz"]), "P %d" % (len(pages) + 2)))
        pages.append(spec)
    if not pages and hazard_only:
        raise HTTPException(404, "no hazard map has been supplied yet")
    if len(pages) == n_hazard and not hazard_only:
        raise HTTPException(404, "no national map has scores for %s yet - compute the "
                                 "national index first" % period)
    cover = None
    if not one_page:
        lines = ["Hazard maps of the whole country" if hazard_only else
                 "Period %s  |  %s national maps  |  %spresent exposure"
                 % (period, TRACK_LABEL.get(track, track), "hazard, " if n_hazard else "")]
        n_sector = len(pages) - n_hazard
        counts = []
        if n_hazard:
            counts.append("%d hazard map(s), the same for every sector" % n_hazard)
        if n_sector:
            counts.append("%d present exposure map(s), one per sector and hazard" % n_sector)
        lines.append("%d map page(s): %s." % (len(pages), "; ".join(counts)))
        if n_sector:
            lines += ["National index: H x E rescaled 0-1 across the whole country, so it is "
                      "comparable across provinces (unlike the provincial maps).",
                      "Maps withheld for now, or not computed, are listed below."]
        lines.append("Contents give the page of each map: H = hazard, P = present exposure.")
        cover = dict(title="Climatica national map series - Sri Lanka", lines=lines,
                     contents=contents, excluded=excluded)
    body = render(pages, divisions, cover=cover)
    if single:
        name = "Climatica_national_%s%s_%s_%s_%s.pdf" % (
            sector.upper(), ("-" + subsector.upper()) if subsector else "", hazard.lower(),
            track, period)
    elif hazard_only:
        name = "Climatica_national_hazard_%s.pdf" % (hazard.lower() if hazard else "all-maps")
    else:
        name = "Climatica_national_all-maps_%s_%s.pdf" % (track, period)
    return Response(content=body, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})
