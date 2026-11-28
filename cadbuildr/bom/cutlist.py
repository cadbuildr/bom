"""Cut list and 1-D stock nesting.

Rows whose BOM data sets ``stock`` + ``cut_length`` (frame members, smooth
rods, threaded rod, extrusions, timber) are pieces cut from purchasable
bars. :func:`cut_list` groups them by (stock, length); :func:`nest_cuts`
plans them onto bars, honouring the saw ``kerf`` and an end ``trim`` per
bar, then shrinks every bar to the shortest available stock length that
still holds its cuts.

Two solvers:

* ``"ffd"`` — first-fit decreasing (Johnson 1974: at most
  11/9 OPT + 6/9 bars, Dósa 2007), fast for any size;
* ``"exact"`` — depth-first branch and bound over every assignment of
  pieces to bars (decreasing order, symmetric bars pruned), minimising the
  total length of stock bought, then the number of bars. Exponential: it
  is used for up to :data:`EXACT_LIMIT` pieces per stock and stops after
  ``node_limit`` search nodes (the best plan found so far is returned and
  marked ``proven=False``).

``method="auto"`` (default) runs FFD, then the exact solver when the stock
has few enough pieces, and keeps the better plan; the plan records both
results (``ffd_mm`` / ``best_mm``) so the FFD gap is visible.

A cut consumes its length plus one kerf, except that the last cut's kerf
may fall off the bar end; ``trim`` is squared off each bar once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .contract import BomError

__all__ = [
    "EXACT_LIMIT",
    "CutListRow",
    "CutTooLongError",
    "NestingError",
    "NestingPlan",
    "StockBar",
    "cut_list",
    "format_cut_list",
    "nest_bom",
    "nest_cuts",
    "nest_plan",
]

LENGTH_DECIMALS = 1
EXACT_LIMIT = 16
_EPS = 1e-9


class NestingError(BomError, ValueError):
    """Bad nesting input: non-positive stock, negative kerf, unknown method."""


class CutTooLongError(NestingError):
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
        if not r.stock or r.cut_length is None or getattr(r, "cut_width", None):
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
    solver: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def bought_mm(self) -> float:
        return sum(b.length for b in self.bars)

    @property
    def cut_mm(self) -> float:
        return sum(c for b in self.bars for c, _ in b.cuts)

    @property
    def waste_pct(self) -> float:
        """Share of bought stock that is not a piece (kerf + trim + offcuts)."""
        bought = self.bought_mm
        return round(100.0 * (1 - self.cut_mm / bought), 2) if bought else 0.0

    def waste_report(self) -> List[Dict[str, Any]]:
        """Per stock: bars bought, cut / kerf+trim / offcut mm and waste %,
        plus the solver used and the FFD gap."""
        out = []
        for stock, s in self.by_stock().items():
            bars = [b for b in self.bars if b.stock == stock]
            loss = sum(b.trim + b.kerf * len(b.cuts) for b in bars)
            out.append(
                {
                    "stock": stock,
                    "bars": len(bars),
                    "bought_mm": round(s["bought_mm"], 3),
                    "cut_mm": round(s["cut_mm"], 3),
                    "kerf_trim_mm": round(
                        min(loss, s["bought_mm"] - s["cut_mm"]), 3
                    ),
                    "offcut_mm": round(sum(b.offcut for b in bars), 3),
                    "waste_pct": s["waste_pct"],
                    **self.solver.get(stock, {}),
                }
            )
        return out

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
            "waste_pct": self.waste_pct,
            "solver": self.solver,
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
            info = self.solver.get(stock, {})
            how = f", {info['method']}" if info.get("method") else ""
            lines.append(f"{stock}: buy {bars} (waste {s['waste_pct']:.1f} %{how})")
            for i, bar in enumerate(b for b in self.bars if b.stock == stock):
                cuts = " + ".join(f"{c:g}" for c, _ in bar.cuts)
                lines.append(
                    f"  bar {i + 1} ({bar.length:g}): {cuts}  | offcut {bar.offcut:.1f}"
                )
        return "\n".join(lines)


Lengths = Union[float, Sequence[float]]


def _as_lengths(value: Lengths, stock: str) -> List[float]:
    try:
        lengths = (
            [float(value)]
            if isinstance(value, (int, float))
            else [float(v) for v in value]
        )
    except (TypeError, ValueError) as exc:
        raise NestingError(
            f"stock lengths for {stock!r} must be numbers, got {value!r}"
        ) from exc
    if not lengths or any(L <= 0 for L in lengths):
        raise NestingError(
            f"stock lengths for {stock!r} must be positive, got {value!r}"
        )
    return sorted(set(lengths))


def _check_pieces(
    pieces: Sequence[Tuple[float, str]], longest: float, trim: float, stock: str
) -> None:
    for length, label in pieces:
        if length <= 0:
            raise NestingError(f"{label}: piece length must be > 0, got {length!r}")
        if length + trim > longest + _EPS:
            raise CutTooLongError(
                f"{label}: a {length:g} mm piece of {stock!r} does not fit the longest "
                f"stock bar ({longest:g} mm, trim {trim:g} mm); add a longer stock length "
                "or split the member"
            )


def _fill(cuts: Sequence[float], kerf: float, trim: float) -> float:
    """Bar length a set of cuts needs (the last kerf falls off the end)."""
    return trim + sum(cuts) + kerf * max(len(cuts) - 1, 0)


def _shortest(need: float, lengths: Sequence[float]) -> float:
    for L in lengths:
        if need <= L + _EPS:
            return L
    return lengths[-1]


def _ffd(
    pieces: Sequence[Tuple[float, str]],
    lengths: Sequence[float],
    stock: str,
    kerf: float,
    trim: float,
) -> List[StockBar]:
    longest = lengths[-1]
    bars: List[StockBar] = []
    for length, label in pieces:
        for bar in bars:
            if bar.fits(length):
                bar.cuts.append((length, label))
                break
        else:
            bar = StockBar(stock, longest, kerf=kerf, trim=trim)
            bar.cuts.append((length, label))
            bars.append(bar)
    for bar in bars:
        bar.length = _shortest(_fill([c for c, _ in bar.cuts], kerf, trim), lengths)
    return bars


def _exact(
    pieces: Sequence[Tuple[float, str]],
    lengths: Sequence[float],
    stock: str,
    kerf: float,
    trim: float,
    upper: float,
    upper_bars: int,
    node_limit: int,
) -> Tuple[Optional[List[StockBar]], bool]:
    """Branch and bound. Returns (bars or None if nothing beats ``upper``,
    proven optimal?). Cost of a plan = sum over bars of the shortest stock
    length that holds the bar; ties broken by bar count."""
    longest = lengths[-1]
    # A piece effectively occupies length + kerf on a bar of capacity
    # longest - trim + kerf (the last kerf falls off the end).
    cap = longest - trim + kerf
    sizes = [p[0] + kerf for p in pieces]
    n = len(pieces)
    suffix = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + pieces[i][0]
    best_key = [(round(upper, 6), upper_bars)]  # (bought mm, bars) to beat
    best: List[Optional[List[List[int]]]] = [None]
    loads: List[float] = []
    members: List[List[int]] = []
    nodes = [0]
    proven = [True]

    def cost_of(load_list: Sequence[float], member_list) -> float:
        return sum(
            _shortest(_fill([pieces[j][0] for j in m], kerf, trim), lengths)
            for m in member_list
        )

    def lower_bound(i: int) -> float:
        # Every open bar costs at least the shortest stock holding it; the
        # remaining pieces need at least their own length in new stock
        # beyond the free room of the open bars.
        open_cost = cost_of(loads, members)
        free = sum(
            _shortest(_fill([pieces[j][0] for j in m], kerf, trim), lengths)
            - _fill([pieces[j][0] for j in m], kerf, trim)
            for m in members
        )
        return open_cost + max(0.0, suffix[i] - free)

    def dfs(i: int) -> None:
        nodes[0] += 1
        if nodes[0] > node_limit:
            proven[0] = False
            return
        if i == n:
            key = (round(cost_of(loads, members), 6), len(members))
            if key < best_key[0]:
                best_key[0] = key
                best[0] = [list(m) for m in members]
            return
        if round(lower_bound(i), 6) > best_key[0][0]:
            return
        size = sizes[i]
        tried = set()
        for b in range(len(loads)):
            if loads[b] + size <= cap + _EPS:
                sig = round(loads[b], 6)
                if sig in tried:
                    continue  # an identical bar was already tried
                tried.add(sig)
                loads[b] += size
                members[b].append(i)
                dfs(i + 1)
                members[b].pop()
                loads[b] -= size
                if nodes[0] > node_limit:
                    return
        loads.append(size)
        members.append([i])
        dfs(i + 1)
        members.pop()
        loads.pop()

    dfs(0)
    if best[0] is None:
        return None, proven[0]
    bars = []
    for m in best[0]:
        bar = StockBar(stock, longest, kerf=kerf, trim=trim)
        bar.cuts = [pieces[j] for j in m]
        bar.length = _shortest(_fill([c for c, _ in bar.cuts], kerf, trim), lengths)
        bars.append(bar)
    return bars, proven[0]


def _plan(
    pieces: Iterable[Tuple[float, str]],
    stock_lengths: Lengths,
    stock: str,
    kerf: float,
    trim: float,
    method: str,
    node_limit: int,
) -> Tuple[List[StockBar], Dict[str, Any]]:
    if method not in ("auto", "ffd", "exact"):
        raise NestingError(f"nesting method {method!r}: use 'auto', 'ffd' or 'exact'")
    if kerf < 0 or trim < 0:
        raise NestingError(f"kerf and trim must be >= 0 (kerf={kerf}, trim={trim})")
    lengths = _as_lengths(stock_lengths, stock)
    ordered = sorted(
        ((float(length), str(label)) for length, label in pieces),
        key=lambda p: (-p[0], p[1]),
    )
    _check_pieces(ordered, lengths[-1], trim, stock)
    bars = _ffd(ordered, lengths, stock, kerf, trim)
    ffd_mm = sum(b.length for b in bars)
    info: Dict[str, Any] = {
        "method": "ffd",
        "pieces": len(ordered),
        "ffd_mm": round(ffd_mm, 3),
        "ffd_bars": len(bars),
        "best_mm": round(ffd_mm, 3),
        "proven": False,
    }
    if method == "ffd" or not ordered:
        info["proven"] = not ordered
        return bars, info
    if method == "auto" and len(ordered) > EXACT_LIMIT:
        return bars, info
    exact, proven = _exact(
        ordered, lengths, stock, kerf, trim, ffd_mm, len(bars), node_limit
    )
    if exact is not None:  # strictly better than FFD
        bars = exact
    info.update(
        method="exact",
        best_mm=round(sum(b.length for b in bars), 3),
        proven=proven,
    )
    return bars, info


def nest_cuts(
    pieces: Iterable[Tuple[float, str]],
    stock_lengths: Lengths,
    *,
    stock: str = "stock",
    kerf: float = 3.0,
    trim: float = 0.0,
    method: str = "auto",
    node_limit: int = 200_000,
) -> List[StockBar]:
    """Nest ``(length, label)`` pieces onto bars of the given stock
    length(s); returns the bars to buy (each shrunk to the shortest stock
    length that holds its cuts).

    ``method``: ``"ffd"``, ``"exact"`` or ``"auto"`` (exact for up to
    :data:`EXACT_LIMIT` pieces, never worse than FFD).

    Raises :class:`CutTooLongError` when a piece (plus ``trim``) is longer
    than the longest bar, :class:`NestingError` on bad input.
    """
    bars, _ = _plan(pieces, stock_lengths, stock, kerf, trim, method, node_limit)
    return bars


def nest_plan(
    pieces: Iterable[Tuple[float, str]],
    stock_lengths: Lengths,
    *,
    stock: str = "stock",
    kerf: float = 3.0,
    trim: float = 0.0,
    method: str = "auto",
    node_limit: int = 200_000,
) -> NestingPlan:
    """:func:`nest_cuts` wrapped in a :class:`NestingPlan` (waste report,
    solver info)."""
    bars, info = _plan(pieces, stock_lengths, stock, kerf, trim, method, node_limit)
    return NestingPlan(bars=bars, kerf=kerf, trim=trim, solver={stock: info})


def nest_bom(
    bom: Any,
    stock_lengths: Union[Lengths, Mapping[str, Lengths]],
    *,
    kerf: float = 3.0,
    trim: float = 0.0,
    method: str = "auto",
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
    solver: Dict[str, Dict[str, Any]] = {}
    for stock, pieces in by_stock.items():
        if isinstance(stock_lengths, Mapping):
            if stock not in stock_lengths:
                raise KeyError(
                    f"no stock length for {stock!r}; give one of: {sorted(by_stock)}"
                )
            lengths = stock_lengths[stock]
        else:
            lengths = stock_lengths
        found, info = _plan(pieces, lengths, stock, kerf, trim, method, 200_000)
        bars.extend(found)
        solver[stock] = info
    return NestingPlan(bars=bars, kerf=kerf, trim=trim, solver=solver)
