"""The provincial scale of H x E includes sector-absent divisions as 0.

History: on 10 Oct 2026 (live QA) absent divisions were left out of the bounds
so the lowest SHOWN division read 0.000. In Dec 2026 (client NOTED-22/23 items
3-4) the owner reversed that: a division without the sector has no exposure,
its product is 0, and that 0 is the lower bound. No database needed.
"""

from __future__ import annotations

from app.engine.vulnerability import _rescale, product_bounds


def test_absent_division_anchors_the_minimum_at_zero():
    products = {1: 0.0, 2: 0.04, 3: 0.20, 4: 0.50}
    absent = {1: True, 2: False, 3: False, 4: False}
    lo, hi = product_bounds(products, absent)
    assert (lo, hi) == (0.0, 0.50)
    shown = [_rescale(products[d], lo, hi) for d in products if not absent[d]]
    # The lowest shown division now reads above 0; the top still reads 1.
    assert min(shown) > 0.0 and max(shown) == 1.0


def test_absent_division_counts_as_zero_even_with_a_nonzero_product():
    # An inverted ("higher is better") exposure variable can leave E > 0 for a
    # division with no sector; "no sector" still means no exposure.
    lo, hi = product_bounds({1: 0.03, 2: 0.05, 3: 0.5}, {1: True, 2: False, 3: False})
    assert (lo, hi) == (0.0, 0.5)


def test_no_absent_divisions_is_unchanged():
    products = {1: 0.01, 2: 0.3, 3: 0.9}
    assert product_bounds(products, {}) == (0.01, 0.9)
    assert product_bounds(products, {1: False, 2: False, 3: False}) == (0.01, 0.9)


def test_every_division_absent():
    products = {1: 0.0, 2: 0.0}
    assert product_bounds(products, {1: True, 2: True}) == (0.0, 0.0)
