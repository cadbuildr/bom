"""1-D bar nesting (FFD + exact) and 2-D sheet nesting: optimality on known
small cases, brute-force cross-checks, validity of every layout."""

import itertools
import random

import pytest

from cadbuildr.bom import (
    CutTooLongError,
    NestingError,
    PanelTooLargeError,
    Sheet,
    SheetNestingError,
    SheetPanel,
    build_bom,
    nest_cuts,
    nest_panels,
    nest_plan,
)
from cadbuildr.foundation import Assembly

# --------------------------------------------------------------------------- #
# 1-D
# --------------------------------------------------------------------------- #


def _pieces(lengths):
    return [(float(L), f"p{i}") for i, L in enumerate(lengths)]


def _fill(cuts, kerf, trim):
    return trim + sum(cuts) + kerf * max(len(cuts) - 1, 0)


def _brute_force(lengths, stock, kerf, trim):
    """Minimum bought length over every set partition of the pieces."""
    stock = sorted(stock)

    def bar_cost(group):
        need = _fill(group, kerf, trim)
        for L in stock:
            if need <= L + 1e-9:
                return L
        return None

    best = [float("inf")]

    def rec(i, groups):
        if i == len(lengths):
            costs = [bar_cost(g) for g in groups]
            if None not in costs:
                best[0] = min(best[0], sum(costs))
            return
        for g in groups:
            g.append(lengths[i])
            if bar_cost(g) is not None:
                rec(i + 1, groups)
            g.pop()
        groups.append([lengths[i]])
        rec(i + 1, groups)
        groups.pop()

    rec(0, [])
    return best[0]


def _assert_valid(bars, lengths, kerf, trim):
    cut = sorted(c for b in bars for c, _ in b.cuts)
    assert cut == sorted(float(L) for L in lengths)
    for b in bars:
        assert _fill([c for c, _ in b.cuts], kerf, trim) <= b.length + 1e-9


def test_exact_beats_ffd_on_the_textbook_case():
    # Capacity 10, pieces 5 4 3 3 3 2: FFD opens 3 bars (5+4 | 3+3+3 | 2),
    # the optimum is 2 bars (5+3+2 | 4+3+3).
    lengths = [5, 4, 3, 3, 3, 2]
    ffd = nest_plan(_pieces(lengths), 10, kerf=0, method="ffd")
    assert len(ffd.bars) == 3
    best = nest_plan(_pieces(lengths), 10, kerf=0, method="exact")
    assert len(best.bars) == 2
    assert sorted(sorted(c for c, _ in b.cuts) for b in best.bars) == [
        [2.0, 3.0, 5.0],
        [3.0, 3.0, 4.0],
    ]
    info = best.solver["stock"]
    assert (info["ffd_mm"], info["best_mm"], info["proven"]) == (30.0, 20.0, True)
    assert best.waste_pct == 0.0
    # auto picks the exact solver for small cases
    assert len(nest_cuts(_pieces(lengths), 10, kerf=0)) == 2


@pytest.mark.parametrize("seed", range(12))
def test_exact_matches_brute_force(seed):
    rng = random.Random(seed)
    n = rng.randint(3, 7)
    lengths = [rng.choice([150, 230, 310, 420, 480, 560, 700]) for _ in range(n)]
    stock = rng.choice([[1000], [800, 1200], [600, 1000, 1500]])
    kerf = rng.choice([0, 3])
    trim = rng.choice([0, 10])
    plan = nest_plan(_pieces(lengths), stock, kerf=kerf, trim=trim, method="exact")
    _assert_valid(plan.bars, lengths, kerf, trim)
    assert plan.solver["stock"]["proven"]
    assert sum(b.length for b in plan.bars) == pytest.approx(
        _brute_force(lengths, stock, kerf, trim)
    )
    ffd = nest_plan(_pieces(lengths), stock, kerf=kerf, trim=trim, method="ffd")
    _assert_valid(ffd.bars, lengths, kerf, trim)
    assert sum(b.length for b in plan.bars) <= sum(b.length for b in ffd.bars) + 1e-9


def test_kerf_and_trim_accounting():
    # 500 + 3 kerf + 500 = 1003 > 1000: two bars; 498.5 + 3 + 498.5 = 1000: one.
    assert len(nest_cuts(_pieces([500, 500]), 1000, kerf=3)) == 2
    assert len(nest_cuts(_pieces([498.5, 498.5]), 1000, kerf=3)) == 1
    # trim is squared off once per bar
    assert len(nest_cuts(_pieces([495, 495]), 1000, kerf=0, trim=10)) == 1
    assert len(nest_cuts(_pieces([496, 496]), 1000, kerf=0, trim=10)) == 2


def test_bars_shrink_to_the_shortest_stock():
    plan = nest_plan(_pieces([700, 250]), [600, 1000, 2000], kerf=0)
    assert sorted(b.length for b in plan.bars) == [1000.0]
    report = plan.waste_report()[0]
    assert report["bought_mm"] == 1000.0 and report["cut_mm"] == 950.0
    assert report["waste_pct"] == pytest.approx(5.0)


def test_large_case_falls_back_to_ffd():
    lengths = [300 + 7 * i for i in range(40)]
    plan = nest_plan(_pieces(lengths), 2000, kerf=3)
    assert plan.solver["stock"]["method"] == "ffd"
    _assert_valid(plan.bars, lengths, 3, 0)


def test_nesting_errors_are_named():
    with pytest.raises(CutTooLongError, match="p0"):
        nest_cuts(_pieces([1200]), 1000)
    with pytest.raises(NestingError):
        nest_cuts(_pieces([100]), [0])
    with pytest.raises(NestingError):
        nest_cuts(_pieces([100]), 1000, kerf=-1)
    with pytest.raises(NestingError, match="method"):
        nest_cuts(_pieces([100]), 1000, method="magic")
    with pytest.raises(NestingError):
        nest_cuts([(0, "zero")], 1000)


# --------------------------------------------------------------------------- #
# 2-D
# --------------------------------------------------------------------------- #


def _assert_layouts_valid(plan, panels, kerf, margin):
    placed = sorted(
        (round(min(p.length, p.width), 6), round(max(p.length, p.width), 6))
        for s in plan.sheets
        for p in s.placements
    )
    assert placed == sorted(
        (round(min(a, b), 6), round(max(a, b), 6)) for a, b, *_ in panels
    )
    for s in plan.sheets:
        for p in s.placements:
            assert p.x >= margin - 1e-9 and p.y >= margin - 1e-9
            assert p.x + p.dx <= s.sheet.length - margin + 1e-9
            assert p.y + p.dy <= s.sheet.width - margin + 1e-9
            assert {p.dx, p.dy} == {p.length, p.width}
        for a, b in itertools.combinations(s.placements, 2):
            apart = (
                a.x + a.dx + kerf <= b.x + 1e-9
                or b.x + b.dx + kerf <= a.x + 1e-9
                or a.y + a.dy + kerf <= b.y + 1e-9
                or b.y + b.dy + kerf <= a.y + 1e-9
            )
            assert apart, (a, b)


def test_four_quarters_fill_one_sheet_exactly():
    panels = [(600, 400, f"q{i}") for i in range(4)]
    plan = nest_panels(panels, (1200, 800), kerf=0)
    assert len(plan.sheets) == 1
    assert plan.waste_pct == 0.0
    _assert_layouts_valid(plan, panels, 0, 0)


def test_two_halves_of_a_plywood_sheet():
    panels = [(2500, 625, "a"), (2500, 625, "b")]
    plan = nest_panels(panels, Sheet(2500, 1250), kerf=0)
    assert len(plan.sheets) == 1 and plan.waste_pct == 0.0
    # with a 3 mm kerf the second half no longer fits: two sheets
    assert len(nest_panels(panels, Sheet(2500, 1250), kerf=3).sheets) == 2


@pytest.mark.parametrize("seed", range(8))
def test_random_layouts_are_valid(seed):
    rng = random.Random(seed)
    panels = [
        (
            rng.randint(100, 1200),
            rng.randint(80, 600),
            f"p{i}",
            rng.choice([None, "length", "width"]),
        )
        for i in range(rng.randint(4, 25))
    ]
    plan = nest_panels(panels, [(2500, 1250), (1250, 1250)], kerf=4, margin=10)
    _assert_layouts_valid(plan, panels, 4, 10)
    used = sum(a * b for a, b, *_ in panels)
    assert plan.used_area == pytest.approx(used)
    assert plan.waste_pct == pytest.approx(
        100 * (1 - used / plan.bought_area), abs=0.01
    )
    for s in plan.sheets:
        for p in s.placements:
            grain = next(g for (L, W, lab, g) in panels if lab == p.label)
            if grain == "length":
                assert not p.rotated
            elif grain == "width":
                assert p.rotated


def test_grain_locks_orientation():
    # 1300 long panel: fits along the 2500 sheet length, not across 1250.
    plan = nest_panels([(1300, 200, "rail", "length")], Sheet(2500, 1250), kerf=0)
    assert not plan.sheets[0].placements[0].rotated
    with pytest.raises(PanelTooLargeError, match="rail"):
        nest_panels([(1300, 200, "rail", "width")], Sheet(2500, 1250))
    # A sheet without grain lets any panel rotate
    free = nest_panels([(1300, 200, "rail", "width")], Sheet(2500, 1250, grain=None))
    assert len(free.sheets) == 1


def test_sheet_shrinks_to_the_smaller_size():
    plan = nest_panels([(500, 500, "a")], [(2500, 1250), (1250, 625)], kerf=0)
    assert (plan.sheets[0].sheet.length, plan.sheets[0].sheet.width) == (1250, 625)


def test_sheet_errors_are_named():
    with pytest.raises(SheetNestingError):
        Sheet(0, 100)
    with pytest.raises(SheetNestingError):
        nest_panels([(100, 100, "a")], (1000, 1000), kerf=-1)
    with pytest.raises(SheetNestingError, match="grain"):
        nest_panels([(100, 100, "a", "diagonal")], (1000, 1000))
    with pytest.raises(PanelTooLargeError):
        nest_panels([(3000, 100, "long")], (2500, 1250))


class Carcass(Assembly):
    def __init__(self):
        for i in range(2):
            p = SheetPanel(length=720, width=560, grain="length")
            p.name = f"side_{i}"
            self.add_component(p)
        for i in range(3):
            p = SheetPanel(length=764, width=540, grain="length")
            p.name = f"shelf_{i}"
            self.add_component(p)
        back = SheetPanel(
            stock="Birch plywood 6.5 mm", length=800, width=720, grain="free"
        )
        back.name = "back"
        self.add_component(back)


def test_bom_panel_list_and_sheet_nesting():
    bom = build_bom(Carcass())
    panels = {(p.stock, p.length, p.width): p.quantity for p in bom.panel_list()}
    assert panels == {
        ("Birch plywood 18 mm", 720.0, 560.0): 2,
        ("Birch plywood 18 mm", 764.0, 540.0): 3,
        ("Birch plywood 6.5 mm", 800.0, 720.0): 1,
    }
    assert bom.cut_list() == []  # panels are not 1-D cut pieces
    plan = bom.nest_sheets(
        {"Birch plywood 18 mm": (2500, 1250), "Birch plywood 6.5 mm": (2500, 1250)},
        kerf=3,
    )
    report = {r["stock"]: r for r in plan.waste_report()}
    used_18 = (2 * 720 * 560 + 3 * 764 * 540) / 1e6
    assert report["Birch plywood 18 mm"]["used_m2"] == pytest.approx(used_18, abs=1e-4)
    assert report["Birch plywood 18 mm"]["sheets"] == {"2500 x 1250": 1}
    assert report["Birch plywood 6.5 mm"]["waste_pct"] == pytest.approx(
        100 * (1 - 0.8 * 0.72 / (2.5 * 1.25)), abs=0.01
    )
    with pytest.raises(KeyError, match="6.5"):
        bom.nest_sheets({"Birch plywood 18 mm": (2500, 1250)})
