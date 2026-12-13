"""Procurement view: what to order from whom.

:func:`procurement_view` turns BOM rows into purchase lines grouped by
vendor. For each bought or stock line it takes the preferred vendor offer
(the first :class:`~cadbuildr.bom.VendorRef` with a SKU, else the first),
multiplies the need by the number of ``builds``, rounds it **up to whole
packs** (``pack_size``), applies the vendor's quantity price breaks to the
pack price, and reports the order quantity, the surplus, the line cost and
the lead time. Lines without a vendor land in the ``"(unsourced)"`` group;
``make`` lines are not purchases and are listed separately.

Stock priced per metre / kg orders the material the pieces need (no
offcut: nest the stock and order bars for that).
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .contract import BomError

__all__ = ["OrderLine", "Procurement", "VendorOrder", "procurement_view"]

UNSOURCED = "(unsourced)"


@dataclass
class OrderLine:
    """One line of a purchase order."""

    row_id: str
    label: str
    need: float
    unit: str
    sku: Optional[str] = None
    url: Optional[str] = None
    pack_size: int = 1
    packs: int = 0
    order_quantity: float = 0.0
    surplus: float = 0.0
    pack_cost: Optional[float] = None
    line_cost: Optional[float] = None
    currency: Optional[str] = None
    lead_time_days: Optional[float] = None
    price_break: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class VendorOrder:
    """Everything to order from one vendor."""

    vendor: str
    lines: List[OrderLine] = field(default_factory=list)

    @property
    def cost(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for line in self.lines:
            if line.line_cost is not None:
                cur = line.currency or "?"
                out[cur] = round(out.get(cur, 0.0) + line.line_cost, 4)
        return out

    @property
    def lead_time_days(self) -> Optional[float]:
        """The slowest line (the order is complete when it arrives)."""
        times = [l.lead_time_days for l in self.lines if l.lead_time_days is not None]
        return max(times) if times else None

    @property
    def unpriced(self) -> List[str]:
        return [l.row_id for l in self.lines if l.line_cost is None]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "vendor": self.vendor,
            "cost": self.cost,
            "lead_time_days": self.lead_time_days,
            "unpriced": self.unpriced,
            "lines": [l.to_dict() for l in self.lines],
        }

    def to_csv(self) -> str:
        """A generic cart sheet: SKU, quantity, description, link."""
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            ["sku", "order_quantity", "packs", "pack_size", "description", "url"]
        )
        for l in self.lines:
            w.writerow(
                [
                    l.sku or "",
                    f"{l.order_quantity:g}",
                    l.packs,
                    l.pack_size,
                    l.label,
                    l.url or "",
                ]
            )
        return buf.getvalue()


@dataclass
class Procurement:
    """Purchase orders per vendor, plus what is made in-house."""

    builds: int
    vendors: List[VendorOrder]
    made: List[Dict[str, Any]]

    def vendor(self, name: str) -> VendorOrder:
        for v in self.vendors:
            if v.vendor == name:
                return v
        raise KeyError(
            f"no orders for vendor {name!r}; vendors: {[v.vendor for v in self.vendors]}"
        )

    @property
    def cost(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for v in self.vendors:
            for cur, amount in v.cost.items():
                out[cur] = round(out.get(cur, 0.0) + amount, 4)
        return out

    @property
    def lead_time_days(self) -> Optional[float]:
        times = [v.lead_time_days for v in self.vendors if v.lead_time_days is not None]
        return max(times) if times else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "builds": self.builds,
            "cost": self.cost,
            "lead_time_days": self.lead_time_days,
            "vendors": [v.to_dict() for v in self.vendors],
            "made": self.made,
        }

    def to_markdown(self) -> str:
        out = [
            f"## Procurement ({self.builds} build{'s' if self.builds != 1 else ''})",
            "",
        ]
        for v in self.vendors:
            cost = ", ".join(f"{a:.2f} {c}" for c, a in v.cost.items()) or "unpriced"
            lead = (
                f", lead time {v.lead_time_days:g} d"
                if v.lead_time_days is not None
                else ""
            )
            out += [
                f"### {v.vendor}: {cost}{lead}",
                "",
                "| SKU | Item | Need | Order | Packs | Line cost |",
                "|---|---|---:|---:|---:|---:|",
            ]
            for l in v.lines:
                line_cost = (
                    f"{l.line_cost:.2f} {l.currency}" if l.line_cost is not None else ""
                )
                out.append(
                    f"| {l.sku or ''} | {l.label} | {l.need:g} {l.unit} | "
                    f"{l.order_quantity:g} | {l.packs} x {l.pack_size} | {line_cost} |"
                )
            out.append("")
        if self.made:
            out.append(
                "Made in-house: "
                + ", ".join(f"{m['quantity']:g} x {m['label']}" for m in self.made)
            )
        return "\n".join(out) + "\n"


def procurement_view(bom: Any, builds: int = 1) -> Procurement:
    """Group the bought / stock rows of ``bom`` by vendor with order
    quantities for ``builds`` copies, rounded up to whole packs."""
    if not isinstance(builds, int) or builds < 1:
        raise BomError(f"procurement: builds must be an integer >= 1, got {builds!r}")
    orders: Dict[str, VendorOrder] = {}
    made: List[Dict[str, Any]] = []
    for row in bom.rows:
        need = float(row.quantity) * builds
        if row.procurement == "make":
            made.append({"row_id": row.id, "label": row.label, "quantity": need})
            continue
        v = row.vendor
        name = v.vendor if v is not None else UNSOURCED
        pack = v.pack_size if v is not None else 1
        per = v.per if v is not None else "each"
        if per == "m":
            if row.unit == "m":
                amount = need
            elif row.unit == "mm":
                amount = need / 1000.0
            elif row.cut_length is not None:
                amount = need * row.cut_length / 1000.0
            else:
                amount = need
            unit = "m"
        elif per == "kg":
            amount = need * row.mass_kg if row.mass_kg is not None else need
            unit = "kg" if row.mass_kg is not None else row.unit
        else:
            amount, unit = need, row.unit
        packs = int(math.ceil(amount / pack - 1e-9)) if amount > 0 else 0
        line = OrderLine(
            row_id=row.id,
            label=row.label,
            need=round(amount, 6),
            unit=unit,
            sku=v.sku if v is not None else None,
            url=v.url if v is not None else None,
            pack_size=pack,
            packs=packs,
            order_quantity=packs * pack,
            surplus=round(packs * pack - amount, 6),
            lead_time_days=row.lead_time,
        )
        if v is not None and v.unit_cost is not None:
            line.pack_cost = v.pack_cost(packs)
            line.price_break = next(
                (q for q, c in reversed(v.price_breaks) if packs + 1e-9 >= q), None
            )
            line.line_cost = round(line.pack_cost * packs, 4)
            line.currency = v.currency or row.currency
        elif row.unit_cost is not None and per == "each" and pack == 1:
            line.pack_cost = row.unit_cost
            line.line_cost = round(row.unit_cost * packs, 4)
            line.currency = row.currency
        orders.setdefault(name, VendorOrder(name)).lines.append(line)
    vendors = sorted(orders.values(), key=lambda o: (o.vendor == UNSOURCED, o.vendor))
    return Procurement(builds=builds, vendors=vendors, made=made)
