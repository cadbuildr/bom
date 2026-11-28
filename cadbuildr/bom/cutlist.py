"""Cut list and 1-D stock nesting.

Rows whose BOM data sets ``stock`` + ``cut_length`` (frame members, smooth
rods, threaded rod, extrusions, timber) are pieces cut from purchasable
bars. :func:`cut_list` groups them by (stock, length); :func:`nest_cuts`
plans them onto bars with first-fit-decreasing, honouring the saw ``kerf``
and an end ``trim`` per bar, then shrinks every bar to the shortest
available stock length that still holds its cuts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .contract import BomError

__all__ = [
    "CutListRow",
    "CutTooLongError",
    "NestingPlan",
    "StockBar",
    "cut_list",
    "format_cut_list",
    "nest_bom",
    "nest_cuts",
]

LENGTH_DECIMALS = 1


class CutTooLongError(BomError, ValueError):
    """A piece is longer than the longest stock bar available for it."""


@dataclass(frozen=True)
class CutListRow:
    """``quantity`` pieces of ``stock`` cut to ``length`` mm."""

    stock: str
    length: float
    quantity: int
    material: Optional[str] = None
    row_ids: Tuple[str, ...] = ()

    @property
    def total_length(self) -> float:
        return self.length * self.quantity

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stock": self.stock,
            "length": self.length,
            "quantity": self.quantity,
            "material": self.material,
            "row_ids": list(self.row_ids),
        }


def cut_list(rows: Iterable[Any]) -> List[CutListRow]:
    """Group BOM rows with ``stock`` and ``cut_length`` into cut pieces,
    sorted by stock then longest first."""
    groups: Dict[Tuple[str, float], Dict[str, Any]] = {}
    for r in rows:
        if not r.stock or r.cut_length is None:
            continue
        key = (r.stock, round(float(r.cut_length), LENGTH_DECIMALS))
        g = groups.setdefault(key, {"qty": 0, "material": r.material, "ids": []})
        g["qty"] += int(round(r.quantity))
        g["ids"].append(r.id)
    out = [
        CutListRow(stock, length, g["qty"], g["material"], tuple(g["ids"]))
        for (stock, length), g in groups.items()
    ]
    out.sort(key=lambda c: (c.stock, -c.length))
    return out


def format_cut_list(rows: Sequence[CutListRow]) -> str:
    header = ("Stock", "Length (mm)", "Qty", "Total (mm)")
    lines = [header] + [
        (r.stock, f"{r.length:g}", str(r.quantity), f"{r.total_length:g}") for r in rows
    ]
    widths = [max(len(line[c]) for line in lines) for c in range(len(header))]
    out = [
        "  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip()
        for line in lines
    ]
    out.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(out)


@dataclass
class StockBar:
    """One purchased bar and the pieces cut from it (``cuts`` in cutting order)."""

    stock: str
    length: float
    cuts: List[Tuple[float, str]] = field(default_factory=list)
    kerf: float = 0.0
    trim: float = 0.0

    @property
    def used(self) -> float:
        """Material consumed: trim + pieces + one kerf per cut."""
        return self.trim + sum(c for c, _ in self.cuts) + self.kerf * len(self.cuts)

    @property
    def offcut(self) -> float:
        return max(self.length - self.used, 0.0)

    def fits(self, length: float) -> bool:
        # ``used`` already holds one kerf per earlier cut; the new piece's own
        # kerf may fall off the bar end (the last cut leaves no offcut).
        return self.used + length <= self.length + 1e-9

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stock": self.stock,
            "length": self.length,
            "cuts": [{"length": c, "label": label} for c, label in self.cuts],
            "used": round(self.used, 3),
            "offcut": round(self.offcut, 3),
        }


@dataclass
class NestingPlan:
    """Bars to buy per stock, with waste figures."""

    bars: List[StockBar]
    kerf: float
    trim: float

    def by_stock(self) -> Dict[str, Dict[str, Any]]:
        """``{stock: {"bars": {length: count}, "bought_mm", "cut_mm", "waste_pct"}}``."""
        out: Dict[str, Dict[str, Any]] = {}
        for bar in self.bars:
            s = out.setdefault(bar.stock, {"bars": {}, "bought_mm": 0.0, "cut_mm": 0.0})
            s["bars"][bar.length] = s["bars"].get(bar.length, 0) + 1
            s["bought_mm"] += bar.length
            s["cut_mm"] += sum(c for c, _ in bar.cuts)
        for s in out.values():
            s["waste_pct"] = (
                round(100.0 * (1 - s["cut_mm"] / s["bought_mm"]), 2)
                if s["bought_mm"]
                else 0.0
            )
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kerf": self.kerf,
            "trim": self.trim,
            "summary": {
                k: {**v, "bars": {f"{L:g}": n for L, n in v["bars"].items()}}
                for k, v in self.by_stock().items()
            },
            "bars": [b.to_dict() for b in self.bars],
        }

    def to_text(self) -> str:
        lines = []
        for stock, s in self.by_stock().items():
            bars = ", ".join(f"{n} x {L:g} mm" for L, n in sorted(s["bars"].items()))
            lines.append(f"{stock}: buy {bars} (waste {s['waste_pct']:.1f} %)")
            for i, bar in enumerate(b for b in self.bars if b.stock == stock):
                cuts = " + ".join(f"{c:g}" for c, _ in bar.cuts)
                lines.append(
                    f"  bar {i + 1} ({bar.length:g}): {cuts}  | offcut {bar.offcut:.1f}"
                )
        return "\n".join(lines)


Lengths = Union[float, Sequence[float]]


def _as_lengths(value: Lengths, stock: str) -> List[float]:
    lengths = (
        [float(value)] if isinstance(value, (int, float)) else [float(v) for v in value]
    )
    if not lengths or any(L <= 0 for L in lengths):
        raise ValueError(f"stock lengths for {stock!r} must be positive, got {value!r}")
    return sorted(set(lengths))


def nest_cuts(
    pieces: Iterable[Tuple[float, str]],
    stock_lengths: Lengths,
    *,
    stock: str = "stock",
    kerf: float = 3.0,
    trim: float = 0.0,
) -> List[StockBar]:
    """First-fit-decreasing 1-D nesting of ``(length, label)`` pieces onto
    bars of the given stock length(s). Fills bars of the longest length,
    then shrinks each bar to the shortest available length that holds it.

    Raises :class:`CutTooLongError` when a piece (plus ``trim``) is longer
    than the longest bar.
    """
    if kerf < 0 or trim < 0:
        raise ValueError(f"kerf and trim must be >= 0 (kerf={kerf}, trim={trim})")
    lengths = _as_lengths(stock_lengths, stock)
    longest = lengths[-1]
    bars: List[StockBar] = []
    for length, label in sorted(pieces, key=lambda p: (-p[0], p[1])):
        if length + trim > longest + 1e-9:
            raise CutTooLongError(
                f"{label}: a {length:g} mm piece of {stock!r} does not fit the longest "
                f"stock bar ({longest:g} mm, trim {trim:g} mm); add a longer stock length "
                "or split the member"
            )
        for bar in bars:
            if bar.fits(length):
                bar.cuts.append((length, label))
                break
        else:
            bar = StockBar(stock, longest, kerf=kerf, trim=trim)
            bar.cuts.append((length, label))
            bars.append(bar)
    for bar in bars:
        for L in lengths:
            if bar.used - (bar.kerf if bar.cuts else 0) <= L + 1e-9:
                bar.length = L
                break
    return bars


def nest_bom(
    bom: Any,
    stock_lengths: Union[Lengths, Mapping[str, Lengths]],
    *,
    kerf: float = 3.0,
    trim: float = 0.0,
) -> NestingPlan:
    """Nest every cut-list row of ``bom``. ``stock_lengths`` is one length
    (or list) for every stock, or ``{stock: lengths}``; a stock missing from
    the mapping raises ``KeyError`` naming it."""
    rows = bom.cut_list()
    by_stock: Dict[str, List[Tuple[float, str]]] = {}
    for r in rows:
        label = r.row_ids[0] if r.row_ids else r.stock
        by_stock.setdefault(r.stock, []).extend([(r.length, label)] * r.quantity)
    bars: List[StockBar] = []
    for stock, pieces in by_stock.items():
        if isinstance(stock_lengths, Mapping):
            if stock not in stock_lengths:
                raise KeyError(
                    f"no stock length for {stock!r}; give one of: {sorted(by_stock)}"
                )
            lengths = stock_lengths[stock]
        else:
            lengths = stock_lengths
        bars.extend(nest_cuts(pieces, lengths, stock=stock, kerf=kerf, trim=trim))
    return NestingPlan(bars=bars, kerf=kerf, trim=trim)
