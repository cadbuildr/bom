"""Panel list and 2-D sheet nesting (plywood, MDF, sheet metal blanks).

Rows whose BOM data sets ``stock`` + ``cut_length`` + ``cut_width`` are
rectangular panels cut from sheet ``stock``. :func:`panel_list` groups
them; :func:`nest_panels` lays them out on stock sheets with a
**guillotine shelf heuristic** (first-fit decreasing height, the "FFDH"
level algorithm of Coffman, Garey, Johnson & Tarjan 1980): panels are
sorted by height and packed left to right on horizontal shelves, shelves
stacked bottom to top, so every layout can be cut with edge-to-edge
(guillotine) saw cuts — what a panel saw or a track saw does.

Coordinates: ``x`` runs along the sheet **length**, ``y`` along its
**width**, origin at the sheet corner. ``kerf`` is left between
neighbouring panels and between shelves; ``margin`` is trimmed off every
sheet edge (factory edges are rarely square or clean).

Grain: a :class:`Sheet` with ``grain="length"`` has its grain (face veneer
direction) along its length. A panel with ``grain="length"`` must have its
grain along its own ``length``, so it is placed unrotated; ``"width"``
forces a 90° rotation; ``None`` (or a sheet without grain) lets the solver
pick either orientation.

Several sheet sizes: every sheet is filled as the largest size, then shrunk
to the smallest size that still holds its layout (as 1-D nesting does).
Two orderings (by height, by area) are tried and the plan buying the least
sheet area wins.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .contract import GRAIN, BomError

__all__ = [
    "PanelListRow",
    "PanelTooLargeError",
    "Placement",
    "Sheet",
    "SheetLayout",
    "SheetNestingError",
    "SheetPlan",
    "nest_bom_sheets",
    "nest_panels",
    "panel_list",
]

_EPS = 1e-9


class SheetNestingError(BomError, ValueError):
    """Bad sheet-nesting input (non-positive sizes, negative kerf, bad grain)."""


class PanelTooLargeError(SheetNestingError):
    """A panel fits no sheet in any orientation its grain allows."""


@dataclass(frozen=True)
class Sheet:
    """A stock sheet: ``length`` x ``width`` mm, grain along its length or none."""

    length: float
    width: float
    grain: Optional[str] = "length"
    name: str = ""

    def __post_init__(self) -> None:
        if not (self.length > 0 and self.width > 0):
            raise SheetNestingError(
                f"Sheet {self.name or ''}: length and width must be > 0, got "
                f"{self.length} x {self.width}"
            )
        if self.grain not in (None, "length"):
            raise SheetNestingError(
                f"Sheet.grain={self.grain!r}: use 'length' (grain along the sheet "
                "length) or None (no grain)"
            )

    @property
    def area(self) -> float:
        return self.length * self.width

    @property
    def label(self) -> str:
        return self.name or f"{self.length:g} x {self.width:g}"


@dataclass(frozen=True)
class PanelListRow:
    """``quantity`` panels of ``stock`` cut to ``length`` x ``width`` mm."""

    stock: str
    length: float
    width: float
    quantity: int
    grain: Optional[str] = None
    material: Optional[str] = None
    row_ids: Tuple[str, ...] = ()

    @property
    def area(self) -> float:
        return self.length * self.width

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stock": self.stock,
            "length": self.length,
            "width": self.width,
            "quantity": self.quantity,
            "grain": self.grain,
            "material": self.material,
            "row_ids": list(self.row_ids),
        }


def panel_list(rows: Iterable[Any]) -> List[PanelListRow]:
    """Group BOM rows with ``stock``, ``cut_length`` and ``cut_width`` into
    panels, sorted by stock then largest first."""
    groups: Dict[Tuple[str, float, float, Optional[str]], Dict[str, Any]] = {}
    for r in rows:
        width = getattr(r, "cut_width", None)
        if not r.stock or r.cut_length is None or width is None:
            continue
        key = (
            r.stock,
            round(float(r.cut_length), 1),
            round(float(width), 1),
            getattr(r, "grain", None),
        )
        g = groups.setdefault(key, {"qty": 0, "material": r.material, "ids": []})
        g["qty"] += int(round(r.quantity))
        g["ids"].append(r.id)
    out = [
        PanelListRow(
            stock, length, width, g["qty"], grain, g["material"], tuple(g["ids"])
        )
        for (stock, length, width, grain), g in groups.items()
    ]
    out.sort(key=lambda p: (p.stock, -p.area, -p.length))
    return out


@dataclass(frozen=True)
class Placement:
    """One panel on a sheet: lower-left corner ``(x, y)``, extents ``dx``
    (along the sheet length) x ``dy`` (along its width)."""

    label: str
    x: float
    y: float
    dx: float
    dy: float
    rotated: bool
    length: float
    width: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "dx": self.dx,
            "dy": self.dy,
            "rotated": self.rotated,
        }


@dataclass
class _Shelf:
    y: float
    height: float
    x: float  # next free x


@dataclass
class SheetLayout:
    """One purchased sheet and the panels laid out on it."""

    stock: str
    sheet: Sheet
    placements: List[Placement] = field(default_factory=list)
    kerf: float = 0.0
    margin: float = 0.0
    _shelves: List[_Shelf] = field(default_factory=list, repr=False)

    @property
    def used_area(self) -> float:
        return sum(p.dx * p.dy for p in self.placements)

    @property
    def waste_pct(self) -> float:
        return round(100.0 * (1 - self.used_area / self.sheet.area), 2)

    @property
    def extent(self) -> Tuple[float, float]:
        """Length x width the layout needs, margins included."""
        if not self.placements:
            return (0.0, 0.0)
        return (
            max(p.x + p.dx for p in self.placements) + self.margin,
            max(p.y + p.dy for p in self.placements) + self.margin,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stock": self.stock,
            "sheet": {
                "length": self.sheet.length,
                "width": self.sheet.width,
                "grain": self.sheet.grain,
            },
            "placements": [p.to_dict() for p in self.placements],
            "used_area_mm2": round(self.used_area, 3),
            "waste_pct": self.waste_pct,
        }

    def to_svg(self, scale: float = 0.2) -> str:
        """A cutting diagram (sheet outline, panels, labels) as inline SVG."""
        from xml.sax.saxutils import escape

        L, W = self.sheet.length, self.sheet.width
        w, h = L * scale, W * scale
        out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" '
            f'width="{w:.0f}" height="{h:.0f}" role="img" '
            f'aria-label="{escape(self.stock)} sheet {L:g} x {W:g} mm">',
            f'<rect x="0" y="0" width="{w:.1f}" height="{h:.1f}" class="sheet"/>',
        ]
        for p in self.placements:
            # SVG y grows downwards: flip so y = 0 is the bottom edge.
            x, y = p.x * scale, (W - p.y - p.dy) * scale
            out.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{p.dx * scale:.1f}" '
                f'height="{p.dy * scale:.1f}" class="panel"/>'
            )
            out.append(
                f'<text x="{x + p.dx * scale / 2:.1f}" y="{y + p.dy * scale / 2:.1f}" '
                f'class="label">{escape(p.label)} {p.length:g}x{p.width:g}</text>'
            )
        out.append("</svg>")
        return "".join(out)


@dataclass
class SheetPlan:
    """Sheets to buy per stock, with layouts and waste figures."""

    sheets: List[SheetLayout]
    kerf: float
    margin: float

    @property
    def bought_area(self) -> float:
        return sum(s.sheet.area for s in self.sheets)

    @property
    def used_area(self) -> float:
        return sum(s.used_area for s in self.sheets)

    @property
    def waste_pct(self) -> float:
        bought = self.bought_area
        return round(100.0 * (1 - self.used_area / bought), 2) if bought else 0.0

    def waste_report(self) -> List[Dict[str, Any]]:
        """Per stock: sheets bought (by size), bought / panel area (m²), waste %."""
        out: Dict[str, Dict[str, Any]] = {}
        for s in self.sheets:
            r = out.setdefault(
                s.stock,
                {"stock": s.stock, "sheets": {}, "bought_m2": 0.0, "used_m2": 0.0},
            )
            r["sheets"][s.sheet.label] = r["sheets"].get(s.sheet.label, 0) + 1
            r["bought_m2"] += s.sheet.area / 1e6
            r["used_m2"] += s.used_area / 1e6
        for r in out.values():
            r["waste_pct"] = (
                round(100.0 * (1 - r["used_m2"] / r["bought_m2"]), 2)
                if r["bought_m2"]
                else 0.0
            )
            r["bought_m2"] = round(r["bought_m2"], 4)
            r["used_m2"] = round(r["used_m2"], 4)
        return list(out.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kerf": self.kerf,
            "margin": self.margin,
            "waste_pct": self.waste_pct,
            "summary": self.waste_report(),
            "sheets": [s.to_dict() for s in self.sheets],
        }

    def to_text(self) -> str:
        lines = []
        for r in self.waste_report():
            sizes = ", ".join(f"{n} x {k} mm" for k, n in r["sheets"].items())
            lines.append(f"{r['stock']}: buy {sizes} (waste {r['waste_pct']:.1f} %)")
            for i, s in enumerate(x for x in self.sheets if x.stock == r["stock"]):
                cuts = ", ".join(
                    f"{p.label} {p.length:g}x{p.width:g}{' (rotated)' if p.rotated else ''}"
                    for p in s.placements
                )
                lines.append(f"  sheet {i + 1} ({s.sheet.label}): {cuts}")
        return "\n".join(lines)


SheetSpec = Union[Sheet, Tuple[float, float], Sequence[Any]]
PanelSpec = Union[Tuple[float, float, str], Tuple[float, float, str, Optional[str]]]


def _as_sheets(value: Any, stock: str) -> List[Sheet]:
    if isinstance(value, Sheet):
        items: List[Any] = [value]
    elif (
        isinstance(value, (tuple, list))
        and len(value) in (2, 3)
        and all(isinstance(v, (int, float)) for v in value[:2])
    ):
        items = [value]
    else:
        items = list(value)
    sheets = []
    for item in items:
        if isinstance(item, Sheet):
            sheets.append(item)
        else:
            try:
                sheets.append(Sheet(*item))
            except TypeError as exc:
                raise SheetNestingError(
                    f"sheet sizes for {stock!r}: {item!r} is not (length, width[, grain])"
                ) from exc
    if not sheets:
        raise SheetNestingError(f"no sheet size given for {stock!r}")
    return sorted(sheets, key=lambda s: s.area)


def _orientations(
    length: float, width: float, grain: Optional[str], sheet: Sheet
) -> List[Tuple[float, float, bool]]:
    """Allowed (dx, dy, rotated) for a panel on ``sheet``."""
    if grain is not None and grain not in GRAIN:
        raise SheetNestingError(f"panel grain {grain!r}: use one of {GRAIN} or None")
    flat = (length, width, False)
    turned = (width, length, True)
    if grain is None or sheet.grain is None:
        return [flat, turned] if length != width else [flat]
    return [flat] if grain == "length" else [turned]


def _place_all(
    panels: Sequence[Tuple[float, float, str, Optional[str]]],
    stock: str,
    sheet: Sheet,
    kerf: float,
    margin: float,
) -> List[SheetLayout]:
    usable_x = sheet.length - 2 * margin
    usable_y = sheet.width - 2 * margin
    layouts: List[SheetLayout] = []

    def fits_in_shelf(shelf: _Shelf, dx: float, dy: float) -> bool:
        gap = kerf if shelf.x > margin + _EPS else 0.0
        return (
            dy <= shelf.height + _EPS and shelf.x + gap + dx <= margin + usable_x + _EPS
        )

    def put(layout: SheetLayout, shelf: _Shelf, panel, o) -> None:
        dx, dy, rotated = o
        gap = kerf if shelf.x > margin + _EPS else 0.0
        x = shelf.x + gap
        layout.placements.append(
            Placement(panel[2], x, shelf.y, dx, dy, rotated, panel[0], panel[1])
        )
        shelf.x = x + dx

    for panel in panels:
        length, width, label, grain = panel
        options = [
            o
            for o in _orientations(length, width, grain, sheet)
            if o[0] <= usable_x + _EPS and o[1] <= usable_y + _EPS
        ]
        if not options:
            raise PanelTooLargeError(
                f"{label}: a {length:g} x {width:g} mm panel of {stock!r} "
                f"(grain {grain or 'free'}) does not fit a {sheet.length:g} x "
                f"{sheet.width:g} mm sheet (margin {margin:g} mm) in any allowed "
                "orientation; use a larger sheet, relax the grain or split the panel"
            )
        placed = False
        # 1) first fit into an existing shelf, least wasted shelf height first
        for layout in layouts:
            best = None
            for shelf in layout._shelves:
                for o in options:
                    if fits_in_shelf(shelf, o[0], o[1]):
                        waste = shelf.height - o[1]
                        if best is None or waste < best[0]:
                            best = (waste, shelf, o)
            if best is not None:
                put(layout, best[1], panel, best[2])
                placed = True
                break
        if placed:
            continue
        # 2) a new shelf on the first sheet with room (lowest shelf first)
        for layout in layouts:
            top = max((s.y + s.height for s in layout._shelves), default=margin)
            y = top + kerf if layout._shelves else margin
            for o in sorted(options, key=lambda o: o[1]):
                if y + o[1] <= margin + usable_y + _EPS:
                    shelf = _Shelf(y, o[1], margin)
                    layout._shelves.append(shelf)
                    put(layout, shelf, panel, o)
                    placed = True
                    break
            if placed:
                break
        if placed:
            continue
        # 3) a new sheet
        layout = SheetLayout(stock, sheet, kerf=kerf, margin=margin)
        o = min(options, key=lambda o: o[1])
        shelf = _Shelf(margin, o[1], margin)
        layout._shelves.append(shelf)
        put(layout, shelf, panel, o)
        layouts.append(layout)
    return layouts


def _shrink(layout: SheetLayout, sizes: Sequence[Sheet]) -> None:
    need_x, need_y = layout.extent
    for s in sizes:  # smallest area first
        if (
            need_x <= s.length + _EPS
            and need_y <= s.width + _EPS
            and s.grain == layout.sheet.grain
        ):
            layout.sheet = s
            return


def nest_panels(
    panels: Iterable[PanelSpec],
    sheets: Any,
    *,
    stock: str = "sheet",
    kerf: float = 3.0,
    margin: float = 0.0,
) -> SheetPlan:
    """Lay out ``(length, width, label[, grain])`` panels on stock sheets.

    ``sheets``: a :class:`Sheet`, a ``(length, width[, grain])`` tuple or a
    list of either (several sizes). Raises :class:`PanelTooLargeError` when
    a panel fits no sheet, :class:`SheetNestingError` on bad input.
    """
    if kerf < 0 or margin < 0:
        raise SheetNestingError(
            f"kerf and margin must be >= 0 (kerf={kerf}, margin={margin})"
        )
    sizes = _as_sheets(sheets, stock)
    largest = max(sizes, key=lambda s: s.area)
    items: List[Tuple[float, float, str, Optional[str]]] = []
    for p in panels:
        if len(p) not in (3, 4):
            raise SheetNestingError(
                f"panel {p!r}: expected (length, width, label[, grain])"
            )
        length, width, label = float(p[0]), float(p[1]), str(p[2])
        grain = p[3] if len(p) == 4 else None
        if length <= 0 or width <= 0:
            raise SheetNestingError(
                f"{label}: panel sizes must be > 0, got {length} x {width}"
            )
        items.append((length, width, label, grain))

    def flat_height(p) -> float:
        opts = _orientations(p[0], p[1], p[3], largest)
        return min(o[1] for o in opts)

    orders = [
        sorted(items, key=lambda p: (-flat_height(p), -p[0] * p[1], p[2])),
        sorted(items, key=lambda p: (-p[0] * p[1], -flat_height(p), p[2])),
    ]
    best: Optional[List[SheetLayout]] = None
    for order in orders:
        layouts = _place_all(order, stock, largest, kerf, margin)
        for layout in layouts:
            _shrink(layout, sizes)
        key = (sum(l.sheet.area for l in layouts), len(layouts))
        if best is None or key < (sum(l.sheet.area for l in best), len(best)):
            best = layouts
    return SheetPlan(sheets=best or [], kerf=kerf, margin=margin)


def nest_bom_sheets(
    bom: Any,
    sheets: Mapping[str, Any],
    *,
    kerf: float = 3.0,
    margin: float = 0.0,
) -> SheetPlan:
    """Nest every panel-list row of ``bom``; ``sheets`` maps each sheet stock
    to its size(s). A stock missing from the mapping raises ``KeyError``."""
    by_stock: Dict[str, List[PanelSpec]] = {}
    for r in bom.panel_list():
        label = r.row_ids[0] if r.row_ids else r.stock
        by_stock.setdefault(r.stock, []).extend(
            [(r.length, r.width, label, r.grain)] * r.quantity
        )
    out: List[SheetLayout] = []
    for stock, panels in by_stock.items():
        if stock not in sheets:
            raise KeyError(
                f"no sheet size for {stock!r}; give one for each of: {sorted(by_stock)}"
            )
        out.extend(
            nest_panels(
                panels, sheets[stock], stock=stock, kerf=kerf, margin=margin
            ).sheets
        )
    return SheetPlan(sheets=out, kerf=kerf, margin=margin)
