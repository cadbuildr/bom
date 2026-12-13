"""Cost estimates: material (mass x price/kg), process time, currencies,
and roll-ups per sub-assembly.

Purchased lines get their price from the vendor or a :class:`PriceBook`
(:mod:`cadbuildr.bom.pricing`). Lines you *make* or cut from stock have no
catalogue price; :func:`apply_costing` estimates one:

* **material**: ``mass_kg x price_per_kg(material)``. The price comes from
  ``material_prices`` when given (a mapping keyword -> price/kg, or a
  callable ``material -> (price, currency) | None``), else from
  ``cadbuildr.stdlib.standards.material(name).cost_per_kg`` when
  cadbuildr-stdlib is installed, else from :data:`MATERIAL_PRICES_USD_KG`.
  Cut stock is costed by the mass of the piece (no offcut share: nest the
  stock and price the bars for that);
* **process**: ``process_time_h x rate[process]`` per piece plus
  ``setup_time_h x rate / batch`` (``rates`` = hourly rates by process,
  passed in by the caller: shop rates vary too much for a default).

The estimate becomes the row's ``unit_cost`` only when the row has no
declared price; ``cost_source`` says which (``"declared"`` / ``"estimate"``).
Currencies are converted with rates the caller passes (``fx``); the library
never fetches exchange rates.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from .contract import BomError

__all__ = [
    "CurrencyError",
    "MATERIAL_PRICES_USD_KG",
    "MATERIAL_PRICE_SOURCES",
    "apply_costing",
    "convert_currency",
    "material_price",
    "rollup_tree",
]


class CurrencyError(BomError, KeyError):
    """A row's currency has no rate in the ``fx`` mapping."""


# Indicative small-quantity prices of stock / filament in USD per kg, used
# only when cadbuildr-stdlib is not installed. Most specific keywords first.
#
# Sources: the same figures as cadbuildr-stdlib ``standards.materials``
# (``cost_per_kg``: 2025 small-quantity stock and filament prices). For
# scale, primary aluminium ingot traded at about 2.8-3.3 USD/kg on the LME
# in November 2026 (https://www.lme.com/en/Metals/Non-ferrous/LME-Aluminium);
# cut-to-size bar and sheet from a stockist cost a small multiple of that.
#
# Estimated: every value below (they move with the market; override them
# with your supplier's prices through ``material_prices``).
MATERIAL_PRICES_USD_KG: Dict[str, float] = {
    "stainless": 4.0,
    "cast iron": 2.0,
    "steel": 1.2,
    "aluminium": 4.5,
    "aluminum": 4.5,
    "brass": 9.0,
    "bronze": 14.0,
    "copper": 11.0,
    "titanium": 40.0,
    "pla": 20.0,
    "petg": 22.0,
    "abs": 22.0,
    "asa": 28.0,
    "nylon": 7.0,
    "pom": 7.0,
    "acetal": 7.0,
    "polycarbonate": 6.0,
    "acrylic": 5.0,
    "plywood": 2.5,
    "mdf": 1.0,
    "oak": 6.0,
    "pine": 1.5,
    "spruce": 1.5,
}

MATERIAL_PRICE_SOURCES = (
    "cadbuildr-stdlib standards.materials cost_per_kg (indicative 2025 USD)",
    "https://www.lme.com/en/Metals/Non-ferrous/LME-Aluminium (ingot reference)",
)

MaterialPrices = Union[
    None,
    Mapping[str, Union[float, Tuple[float, str]]],
    Callable[[str], Optional[Tuple[float, str]]],
]


def _keyword_lookup(table: Mapping[str, Any], material: str) -> Optional[Any]:
    text = " " + re.sub(r"[^a-z0-9]+", " ", material.lower()) + " "
    for keyword, value in table.items():
        if f" {keyword.lower()} " in text:
            return value
    return None


def _stdlib_price(material: str) -> Optional[Tuple[float, str]]:
    try:
        from cadbuildr.stdlib.standards import material as stdlib_material
    except Exception:  # stdlib not installed: use the local table
        return None
    try:
        m = stdlib_material(material)
    except Exception:  # unknown to stdlib
        return None
    return float(m.cost_per_kg), "USD"


def material_price(
    material: Optional[str], prices: MaterialPrices = None, currency: str = "USD"
) -> Optional[Tuple[float, str, str]]:
    """``(price_per_kg, currency, source)`` of a material name, or ``None``.

    ``prices`` (a keyword mapping in ``currency``, or a callable) wins, then
    cadbuildr-stdlib, then :data:`MATERIAL_PRICES_USD_KG`.
    """
    if not material:
        return None
    if callable(prices):
        found = prices(material)
        if found is not None:
            return float(found[0]), str(found[1]), "custom"
    elif prices:
        found = _keyword_lookup(prices, material)
        if found is not None:
            if isinstance(found, tuple):
                return float(found[0]), str(found[1]), "custom"
            return float(found), currency, "custom"
    found = _stdlib_price(material)
    if found is not None:
        return found[0], found[1], "stdlib"
    value = _keyword_lookup(MATERIAL_PRICES_USD_KG, material)
    if value is not None:
        return float(value), "USD", "table"
    return None


def _convert(
    amount: float, src: Optional[str], dst: str, fx: Optional[Mapping[str, float]]
) -> Optional[float]:
    if src is None or src == dst:
        return amount
    if fx is None:
        return None
    if src not in fx:
        raise CurrencyError(
            f"no exchange rate for {src!r} -> {dst!r}; fx has {sorted(fx)}"
        )
    return amount * float(fx[src])


def apply_costing(
    bom: Any,
    *,
    rates: Optional[Mapping[str, float]] = None,
    material_prices: MaterialPrices = None,
    currency: str = "EUR",
    fx: Optional[Mapping[str, float]] = None,
    batch: int = 1,
) -> Any:
    """A copy of ``bom`` with ``material_cost`` / ``process_cost`` (per
    piece, in ``currency``) on make and stock rows, and ``unit_cost`` filled
    from them where no price was declared.

    ``rates``: hourly rate per ``process`` (``{"cnc": 60, "saw": 35}``) in
    ``currency``; a ``"default"`` key applies to any process not listed.
    ``fx``: rates to ``currency`` (``{"USD": 0.92}``); needed when a
    material price is in another currency (the built-in table is USD).
    ``batch``: pieces sharing one setup.
    """
    if batch < 1:
        raise BomError(f"apply_costing: batch must be >= 1, got {batch}")
    rates = dict(rates or {})
    for name, value in rates.items():
        if value < 0:
            raise BomError(
                f"apply_costing: rate for {name!r} must be >= 0, got {value}"
            )
    rows = []
    for row in bom.rows:
        if row.procurement not in ("make", "stock"):
            rows.append(row)
            continue
        material_cost = None
        if row.mass_kg is not None:
            price = material_price(row.material, material_prices, currency)
            if price is not None:
                per_kg, cur, _ = price
                converted = _convert(per_kg, cur, currency, fx)
                if converted is None:
                    raise CurrencyError(
                        f"{row.id}: material price is in {cur}; pass fx={{'{cur}': rate}} "
                        f"to cost in {currency}"
                    )
                material_cost = round(row.mass_kg * converted, 6)
        process_cost = None
        if row.process_time_h is not None or row.setup_time_h is not None:
            rate = rates.get(row.process or "", rates.get("default"))
            if rate is not None:
                process_cost = round(
                    float(rate) * (row.process_time_h or 0.0)
                    + float(rate) * (row.setup_time_h or 0.0) / batch,
                    6,
                )
        updates: Dict[str, Any] = {
            "material_cost": material_cost,
            "process_cost": process_cost,
        }
        if row.unit_cost is None and (
            material_cost is not None or process_cost is not None
        ):
            updates["unit_cost"] = round(
                (material_cost or 0.0) + (process_cost or 0.0), 6
            )
            updates["currency"] = currency
            updates["cost_source"] = "estimate"
        rows.append(dataclasses.replace(row, **updates))
    return dataclasses.replace(bom, rows=rows)


def convert_currency(bom: Any, currency: str, fx: Mapping[str, float]) -> Any:
    """Every priced row of ``bom`` expressed in ``currency``. ``fx[code]``
    is the value of one unit of ``code`` in ``currency``. Raises
    :class:`CurrencyError` naming a missing rate."""
    rows = []
    for row in bom.rows:
        if row.unit_cost is None or row.currency in (None, currency):
            rows.append(row)
            continue
        factor = _convert(1.0, row.currency, currency, fx)
        rows.append(
            dataclasses.replace(
                row,
                unit_cost=round(row.unit_cost * factor, 6),
                material_cost=(
                    None
                    if row.material_cost is None
                    else round(row.material_cost * factor, 6)
                ),
                process_cost=(
                    None
                    if row.process_cost is None
                    else round(row.process_cost * factor, 6)
                ),
                currency=currency,
            )
        )
    return dataclasses.replace(bom, rows=rows)


def rollup_tree(bom: Any) -> Dict[str, Any]:
    """Totals per (sub-)assembly, nested like the model tree.

    Returns ``{"name", "path", "totals", "children": [...]}`` where
    ``totals`` (lines / pieces / mass / cost per currency, unknowns) count
    everything at or below that assembly; quantities come from each row's
    ``where_used``, so a part used in two sub-assemblies is split between
    them.
    """
    from .bom import _rollup

    paths: Dict[str, List[Any]] = {}
    for row in bom.rows:
        for parent, qty in row.where_used.items():
            parts = [p for p in parent.split("/") if p] or [bom.root]
            for depth in range(1, len(parts) + 1):
                key = "/".join(parts[:depth])
                paths.setdefault(key, []).append(dataclasses.replace(row, quantity=qty))

    def merged(rows: List[Any]) -> List[Any]:
        by_id: Dict[str, Any] = {}
        for r in rows:
            if r.id in by_id:
                by_id[r.id] = dataclasses.replace(
                    by_id[r.id], quantity=by_id[r.id].quantity + r.quantity
                )
            else:
                by_id[r.id] = r
        return list(by_id.values())

    def node(path: str) -> Dict[str, Any]:
        prefix = path + "/"
        children = sorted(
            k for k in paths if k.startswith(prefix) and "/" not in k[len(prefix) :]
        )
        return {
            "name": path.rsplit("/", 1)[-1],
            "path": path,
            "totals": _rollup(merged(paths.get(path, []))),
            "children": [node(c) for c in children],
        }

    roots = sorted(k for k in paths if "/" not in k)
    if not roots:
        return {
            "name": bom.root,
            "path": bom.root,
            "totals": _rollup([]),
            "children": [],
        }
    if len(roots) == 1:
        return node(roots[0])
    return {
        "name": bom.root,
        "path": "",
        "totals": bom.totals(),
        "children": [node(r) for r in roots],
    }
