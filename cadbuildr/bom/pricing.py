"""Cost hooks and purchasing links.

A :class:`PriceBook` maps BOM keys to prices; :meth:`Bom.priced` fills each
row's ``unit_cost`` from the first key that matches, in order: row id, part
number, designation, stock. Stock priced ``per="m"`` costs
``price x cut_length / 1000`` per piece; ``per="kg"`` uses the row mass.
Any callable ``row -> Price | None`` works in place of a book (a live
supplier API, a spreadsheet lookup).

Purchasing links are *search* links built from vendor URL templates
(:data:`SEARCH_TEMPLATES`, extend with :func:`register_vendor`): they never
invent a SKU. Rows that already carry a vendor SKU keep it.
"""

from __future__ import annotations

import csv
import dataclasses
import io
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Union
from urllib.parse import quote_plus

from .contract import BomError, VendorRef

__all__ = [
    "Price",
    "PriceBook",
    "SEARCH_TEMPLATES",
    "UnknownVendorError",
    "apply_prices",
    "add_search_links",
    "register_vendor",
    "search_query",
]


class UnknownVendorError(BomError, KeyError):
    """No search template is registered under that vendor name."""


@dataclass(frozen=True)
class Price:
    """A price: ``unit_cost`` in ``currency`` per ``per`` (``each`` / ``m`` / ``kg``)."""

    unit_cost: float
    currency: str = "EUR"
    per: str = "each"
    vendor: Optional[str] = None
    sku: Optional[str] = None
    url: Optional[str] = None
    pack_size: int = 1

    def __post_init__(self) -> None:
        if self.per not in ("each", "m", "kg"):
            raise ValueError(f"Price.per={self.per!r}: expected 'each', 'm' or 'kg'")
        if self.unit_cost < 0:
            raise ValueError(f"Price.unit_cost must be >= 0, got {self.unit_cost}")


class PriceBook:
    """Prices keyed by row id, part number, designation or stock name."""

    def __init__(
        self,
        prices: Optional[Mapping[str, Union[Price, float, Mapping[str, Any]]]] = None,
        currency: str = "EUR",
    ) -> None:
        self.currency = currency
        self.prices: Dict[str, Price] = {}
        for key, value in (prices or {}).items():
            self.add(key, value)

    def add(
        self, key: str, value: Union[Price, float, Mapping[str, Any]]
    ) -> "PriceBook":
        if isinstance(value, Price):
            price = value
        elif isinstance(value, (int, float)):
            price = Price(float(value), self.currency)
        else:
            price = Price(**{"currency": self.currency, **dict(value)})
        self.prices[key] = price
        return self

    @classmethod
    def from_csv(cls, text: str, currency: str = "EUR") -> "PriceBook":
        """Columns: ``key, unit_cost`` and optionally ``currency, per,
        vendor, sku, url, pack_size``."""
        book = cls(currency=currency)
        for line in csv.DictReader(io.StringIO(text)):
            if not line.get("key"):
                continue
            entry: Dict[str, Any] = {"unit_cost": float(line["unit_cost"])}
            for name in ("currency", "per", "vendor", "sku", "url"):
                if line.get(name):
                    entry[name] = line[name]
            if line.get("pack_size"):
                entry["pack_size"] = int(line["pack_size"])
            book.add(line["key"], entry)
        return book

    def __call__(self, row: Any) -> Optional[Price]:
        for key in (row.id, row.part_number, row.designation, row.stock):
            if key and key in self.prices:
                return self.prices[key]
        return None


def _piece_cost(row: Any, price: Price) -> Optional[float]:
    per_pack = price.unit_cost / max(price.pack_size, 1)
    if price.per == "each":
        return per_pack
    if price.per == "m":
        if row.unit == "m":
            return per_pack
        if row.unit == "mm":
            return per_pack / 1000.0
        if row.cut_length is None:
            raise BomError(
                f"{row.id}: priced per metre but the row has no cut_length; "
                "price it 'each' or give the part a cut length"
            )
        return per_pack * row.cut_length / 1000.0
    if row.mass_kg is None:
        raise BomError(f"{row.id}: priced per kg but the row's mass is unknown")
    return per_pack * row.mass_kg


def apply_prices(bom: Any, book: Callable[[Any], Optional[Price]]) -> Any:
    rows = []
    for row in bom.rows:
        price = book(row)
        if price is None:
            rows.append(row)
            continue
        vendors = row.vendors
        if price.vendor and not any(v.vendor == price.vendor for v in vendors):
            vendors = vendors + (
                VendorRef(
                    price.vendor,
                    price.sku,
                    price.url,
                    price.unit_cost,
                    price.currency,
                    price.per,
                    price.pack_size,
                ),
            )
        rows.append(
            dataclasses.replace(
                row,
                unit_cost=_piece_cost(row, price),
                currency=price.currency,
                vendors=vendors,
            )
        )
    return dataclasses.replace(bom, rows=rows)


# --------------------------------------------------------------------------- #
# Purchasing links
# --------------------------------------------------------------------------- #

SEARCH_TEMPLATES: Dict[str, str] = {
    "misumi": "https://us.misumi-ec.com/vona2/result/?Keyword={q}",
    "digikey": "https://www.digikey.com/en/products/result?keywords={q}",
    "octopart": "https://octopart.com/search?q={q}",
    "google": "https://www.google.com/search?q={q}",
}


def register_vendor(name: str, template: str) -> None:
    """Add a search URL template; ``{q}`` is replaced by the URL-encoded query."""
    if "{q}" not in template:
        raise ValueError(
            f"vendor template for {name!r} must contain {{q}}: {template!r}"
        )
    SEARCH_TEMPLATES[name] = template


def search_query(row: Any) -> str:
    """What to search for: part number, else designation (+ stock), else name."""
    if row.part_number:
        return row.part_number
    if row.stock:
        return row.stock
    return row.designation or row.name


def add_search_links(bom: Any, vendors: Iterable[str]) -> Any:
    vendors = list(vendors)
    for name in vendors:
        if name not in SEARCH_TEMPLATES:
            raise UnknownVendorError(
                f"no search template for vendor {name!r}; known: {sorted(SEARCH_TEMPLATES)} "
                "(add one with cadbuildr.bom.register_vendor)"
            )
    rows = []
    for row in bom.rows:
        if row.procurement == "make":
            rows.append(row)
            continue
        refs = list(row.vendors)
        have = {v.vendor for v in refs}
        q = quote_plus(search_query(row))
        for name in vendors:
            if name not in have:
                refs.append(VendorRef(name, url=SEARCH_TEMPLATES[name].format(q=q)))
        rows.append(dataclasses.replace(row, vendors=tuple(refs)))
    return dataclasses.replace(bom, rows=rows)
