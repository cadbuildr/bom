"""BOM data checks as foundation check issues (the ``__checks__`` hook).

:func:`bom_issues` lists what stops a BOM from being ordered or costed:

=====================  ========  ==================================================
code                   severity  when
=====================  ========  ==================================================
``bom.unpriced``       info      a row has no unit cost
``bom.missing_sku``    warning   a ``buy`` row has no vendor SKU
``bom.missing_part_number`` info a ``buy`` row has no part number
``bom.missing_material`` warning a ``make`` / ``stock`` row has no material
``bom.unknown_mass``   info      a row's mass is unknown
``bom.missing_lead_time`` info   a ``buy`` row with a vendor has no lead time
``bom.mixed_currency`` warning   priced rows use more than one currency
=====================  ========  ==================================================

Assemblies opt in with the mixin, which adds a ``__checks__`` hook (it
never overrides ``check()``)::

    class Machine(BomChecks, Assembly):
        ...

    machine.check()   # foundation collects the BOM issues with the others

or, without subclassing, ``attach_bom_checks(assembly)`` attaches a
snapshot :class:`cadbuildr.foundation.checks.Report`.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

__all__ = ["BOM_CHECK_CODES", "BomChecks", "attach_bom_checks", "bom_issues"]

BOM_CHECK_CODES = (
    "bom.unpriced",
    "bom.missing_sku",
    "bom.missing_part_number",
    "bom.missing_material",
    "bom.unknown_mass",
    "bom.missing_lead_time",
    "bom.mixed_currency",
)


def _issue(
    severity: str, code: str, message: str, components: Iterable[str], fix: str
) -> Dict[str, Any]:
    from cadbuildr.foundation.checks import issue

    return issue(severity, code, message, components=list(components), fix=fix)


def bom_issues(
    bom: Any, *, codes: Optional[Iterable[str]] = None
) -> List[Dict[str, Any]]:
    """Issues of a built :class:`cadbuildr.bom.Bom` (or a Part / Assembly,
    built first). ``codes`` restricts the result to those check codes."""
    from .bom import Bom, build_bom

    if not isinstance(bom, Bom):
        bom = build_bom(bom)
    wanted = set(codes) if codes is not None else set(BOM_CHECK_CODES)
    unknown = wanted - set(BOM_CHECK_CODES)
    if unknown:
        raise ValueError(
            f"unknown BOM check code(s) {sorted(unknown)}; known: {BOM_CHECK_CODES}"
        )
    out: List[Dict[str, Any]] = []

    def add(severity: str, code: str, rows: List[Any], what: str, fix: str) -> None:
        if code not in wanted or not rows:
            return
        ids = [r.id for r in rows]
        out.append(
            _issue(
                severity,
                code,
                f"{len(rows)} BOM line(s) {what}: {', '.join(ids)}",
                [r.example_path or r.id for r in rows],
                fix,
            )
        )

    rows = list(bom.rows)
    buy = [r for r in rows if r.procurement == "buy"]
    add(
        "info",
        "bom.unpriced",
        [r for r in rows if r.unit_cost is None],
        "have no price",
        "add a PriceBook (bom.priced) or vendor unit_cost; make/stock rows: bom.costed()",
    )
    add(
        "warning",
        "bom.missing_sku",
        [r for r in buy if not any(v.sku for v in r.vendors)],
        "are bought but have no vendor SKU",
        "set_bom(part, vendors=[VendorRef(vendor, sku=..., url=...)])",
    )
    add(
        "info",
        "bom.missing_part_number",
        [r for r in buy if not r.part_number],
        "are bought but have no part number",
        "set_bom(part, part_number=...)",
    )
    add(
        "warning",
        "bom.missing_material",
        [r for r in rows if r.procurement in ("make", "stock") and not r.material],
        "are made or cut from stock but name no material",
        "set_bom(part, material=...) so mass and material cost can be computed",
    )
    add(
        "info",
        "bom.unknown_mass",
        [r for r in rows if r.mass_kg is None],
        "have no mass",
        "give mass_kg, or volume_mm3 with a material of known density",
    )
    add(
        "info",
        "bom.missing_lead_time",
        [r for r in buy if r.vendors and r.lead_time is None],
        "have a vendor but no lead time",
        "VendorRef(..., lead_time_days=...)",
    )
    currencies = sorted(
        {r.currency for r in rows if r.unit_cost is not None and r.currency}
    )
    if "bom.mixed_currency" in wanted and len(currencies) > 1:
        out.append(
            _issue(
                "warning",
                "bom.mixed_currency",
                f"priced rows use {len(currencies)} currencies ({', '.join(currencies)}): "
                "totals are per currency",
                [],
                "bom.converted(currency, fx={...}) with your exchange rates",
            )
        )
    return out


class BomChecks:
    """Mixin adding BOM data checks to an Assembly's ``__checks__`` hook.

    Set ``bom_check_codes`` on the class to choose which checks run.
    """

    bom_check_codes: Optional[tuple] = None

    def __checks__(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        parent = getattr(super(), "__checks__", None)
        if callable(parent):
            found += list(parent() or [])
        found += bom_issues(self, codes=self.bom_check_codes)
        return found


def attach_bom_checks(component: Any, codes: Optional[Iterable[str]] = None) -> Any:
    """Attach the BOM issues of ``component`` (as built now) as a foundation
    ``Report``; returns the report. Rebuild-sensitive: call it after the
    model is complete."""
    from cadbuildr.foundation.checks import Report

    report = Report(title="BOM", issues=bom_issues(component, codes=codes))
    return report.attach(component)
