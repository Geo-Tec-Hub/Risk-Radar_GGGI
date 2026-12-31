"""National hazard maps in the PDF export (client request, 31 Dec 2026).

No database: the queries are stubbed and render() is captured, so these check
which pages are asked for, not how they are drawn."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

pytest.importorskip("reportlab")

from app.engine import national  # noqa: E402
from app.maps import pdf  # noqa: E402
from app.maps.layers import _hazard_ranks  # noqa: E402
from app.routers import maps  # noqa: E402

HAZARDS = [{"code": c, "name": c.title()} for c in ("drought", "flood", "landslide")]


class _Conn:
    async def fetch(self, *_):
        return HAZARDS

    async def fetchrow(self, *_):
        return {"sector": "Tourism", "subsector": None, "hazard": "Flood"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


POOL = SimpleNamespace(acquire=_Conn)


@pytest.fixture
def printed(monkeypatch):
    codes = list(_hazard_ranks())
    out = {}

    async def divisions(*_):
        return [pdf.Division(c, c, [], None) for c in codes]

    async def scopes(*_):
        return [dict(sector="TOURISM", subsector=None, hazard="flood")]

    async def results(**_):
        return [SimpleNamespace(dsCode=codes[0], state="assessed", value=0.5,
                                hazardIndex=0.5, exposureIndex=0.5)]

    def render(pages, divs, cover=None):
        out.update(pages=pages, cover=cover)
        return b"%PDF"

    monkeypatch.setattr(pdf, "load_divisions", divisions)
    monkeypatch.setattr(pdf, "render", render)
    monkeypatch.setattr(national, "national_scopes", scopes)
    monkeypatch.setattr(maps, "vulnerability_results", results)
    return out


def _run(layers, sector=None, hazard=None, track="final"):
    return asyncio.run(maps._national_pdf(POOL, "2021-2025", track, layers, sector, None, hazard))


def test_series_opens_with_every_hazard_map(printed):
    _run(["vulnerability", "hazard"])
    assert [p.layer for p in printed["pages"]] == ["hazard"] * 3 + ["vulnerability"]
    assert [page for _, page in printed["cover"]["contents"]] == ["H 2", "H 3", "H 4", "P 5"]
    # Every registered division is on the hazard page, none left out.
    assert set(printed["pages"][0].states) == set(_hazard_ranks())


def test_series_without_hazard_is_unchanged(printed):
    _run(["vulnerability"])
    assert [p.layer for p in printed["pages"]] == ["vulnerability"]


def test_hazard_maps_alone_need_no_track(printed):
    r = _run(["hazard"], track="community")
    assert [p.layer for p in printed["pages"]] == ["hazard"] * 3
    assert "Climatica_national_hazard_all-maps.pdf" in r.headers["content-disposition"]


def test_one_hazard_map_is_one_page_without_a_cover(printed):
    # The sector picked on screen does not matter to a hazard map.
    r = _run(["hazard"], sector="TOURISM", hazard="flood")
    assert [p.title for p in printed["pages"]] == ["Hazard - Flood (national)"]
    assert printed["cover"] is None
    assert "Climatica_national_hazard_flood.pdf" in r.headers["content-disposition"]


def test_single_sector_map_and_bad_requests(printed):
    _run(["vulnerability", "hazard"], sector="TOURISM", hazard="flood")
    assert [p.layer for p in printed["pages"]] == ["vulnerability"]
    with pytest.raises(HTTPException) as e:
        _run(["hazard"], hazard="tsunami")
    assert e.value.status_code == 404
