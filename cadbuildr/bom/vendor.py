"""Shared vendor catalog loader for ``cadbuildr`` vendor libraries.

Provides a small, dependency-light CSV catalog loader (:class:`VendorCatalog`),
typed catalog entries (:class:`VendorRow`), and case/separator-insensitive SKU
normalization (:func:`normalize_sku`) so vendor libraries do not duplicate
catalog parsing or BOM row construction.
"""

from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple, Union

__all__ = [
    "VendorCatalog",
    "VendorRow",
    "normalize_sku",
]

_NON_ALNUM_RE = re.compile(r"[^A-Za-z0-9]+")


def normalize_sku(sku: str) -> str:
    """Return a canonical case- and separator-insensitive SKU key.

    Strips whitespace and punctuation separators (hyphens, underscores,
    spaces, slashes, dots) and uppercases remaining alphanumeric characters.
    """
    return _NON_ALNUM_RE.sub("", str(sku)).upper()


@dataclass(frozen=True)
class VendorRow:
    """One row from a vendor ``CATALOG.csv`` file."""

    part_number: str
    component: str = ""
    family: str = ""
    category: str = ""
    source_url: str = ""
    status: str = ""
    level: str = ""
    notes: str = ""
    raw: Dict[str, str] = field(default_factory=dict)

    @property
    def normalized_sku(self) -> str:
        """Canonical normalized key for :attr:`part_number`."""
        return normalize_sku(self.part_number)

    @property
    def is_modeled(self) -> bool:
        """True when the catalog row's status is ``modeled``."""
        return self.status.strip().lower() == "modeled"


class VendorCatalog:
    """In-memory index of a vendor ``CATALOG.csv`` table.

    Lookups via :meth:`get`, ``__getitem__``, and ``in`` are case- and
    separator-insensitive through :func:`normalize_sku`.
    """

    def __init__(
        self,
        rows: Iterable[VendorRow] = (),
        *,
        vendor: Optional[str] = None,
    ) -> None:
        self.vendor: Optional[str] = vendor
        self._rows: Tuple[VendorRow, ...] = tuple(rows)
        self._by_key: Dict[str, VendorRow] = {}
        for row in self._rows:
            key = normalize_sku(row.part_number)
            if key and key not in self._by_key:
                self._by_key[key] = row

    @classmethod
    def from_csv(
        cls,
        path: Union[str, os.PathLike[str]],
        *,
        vendor: Optional[str] = None,
        encoding: str = "utf-8-sig",
    ) -> "VendorCatalog":
        """Load a :class:`VendorCatalog` from a CSV file.

        Handles optional UTF-8 BOMs, trims surrounding whitespace on headers
        and cells, skips completely blank rows, and preserves all columns in
        each :class:`VendorRow`'s ``raw`` dict.
        """
        csv_path = Path(path)
        parsed: List[VendorRow] = []
        with csv_path.open("r", encoding=encoding, newline="") as fh:
            reader = csv.DictReader(fh)
            for raw_row in reader:
                if not raw_row:
                    continue
                clean: Dict[str, str] = {}
                for k, v in raw_row.items():
                    if k is None:
                        continue
                    clean[k.strip()] = (v or "").strip()
                part_number = clean.get("part_number") or clean.get("sku", "")
                component = clean.get("component", "")
                if not part_number and not component:
                    continue
                parsed.append(
                    VendorRow(
                        part_number=part_number,
                        component=component,
                        family=clean.get("family", ""),
                        category=clean.get("category", ""),
                        source_url=clean.get("source_url", ""),
                        status=clean.get("status", ""),
                        level=clean.get("level", ""),
                        notes=clean.get("notes", ""),
                        raw=clean,
                    )
                )
        return cls(parsed, vendor=vendor)

    @property
    def rows(self) -> Tuple[VendorRow, ...]:
        """All catalog rows in file order."""
        return self._rows

    def __len__(self) -> int:
        return len(self._rows)

    def __iter__(self) -> Iterator[VendorRow]:
        return iter(self._rows)

    def __contains__(self, part_number: object) -> bool:
        if not isinstance(part_number, str):
            return False
        return normalize_sku(part_number) in self._by_key

    def __getitem__(self, part_number: str) -> VendorRow:
        row = self.get(part_number)
        if row is None:
            raise KeyError(part_number)
        return row

    def keys(self) -> List[str]:
        """Return canonical part numbers in catalog order."""
        return [row.part_number for row in self._rows]

    def get(
        self,
        part_number: str,
        default: Optional[VendorRow] = None,
    ) -> Optional[VendorRow]:
        """Look up a row by ``part_number`` (case- and separator-insensitive)."""
        return self._by_key.get(normalize_sku(part_number), default)

    def by_family(self, family: str) -> List[VendorRow]:
        """Return all rows belonging to ``family`` (case-insensitive)."""
        target = family.strip().lower()
        return [row for row in self._rows if row.family.strip().lower() == target]

    def modeled(self) -> List[VendorRow]:
        """Return all rows whose status is ``modeled``."""
        return [row for row in self._rows if row.is_modeled]

    def bom_row(
        self,
        part_number: str,
        qty: Union[int, float] = 1,
        *,
        unit: str = "ea",
        make: str = "buy",
        vendor: Optional[str] = None,
        notes: Optional[str] = None,
        **extra: Any,
    ) -> Dict[str, Any]:
        """Build a BOM row dict for ``part_number`` suitable for CSV export.

        Raises :class:`KeyError` if ``part_number`` is not in the catalog.
        Additional keyword arguments override or extend the returned dict.
        """
        row = self[part_number]
        out: Dict[str, Any] = {
            "part_number": row.part_number,
            "description": row.component or row.part_number,
            "quantity": qty,
            "unit": unit,
            "make": make,
            "category": row.category,
            "family": row.family,
            "vendor": vendor if vendor is not None else (self.vendor or ""),
            "vendor_part_number": row.part_number,
            "source_url": row.source_url,
            "notes": row.notes if notes is None else notes,
        }
        out.update(extra)
        return out
