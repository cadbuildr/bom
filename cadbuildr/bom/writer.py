"""Deterministic ASME Y14.34 BOM CSV writer.

Provides :func:`write_bom_csv` so project ``bom/make_bom.py`` scripts do not
duplicate CSV sorting, find-number assignment, and UTF-8 LF serialization.
"""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "ASME_Y14_34_COLUMNS",
    "write_bom_csv",
]

#: Standard ASME Y14.34 parts-list column order.
ASME_Y14_34_COLUMNS: Tuple[str, ...] = (
    "find_number",
    "part_number",
    "description",
    "quantity",
    "unit",
    "make",
    "material",
    "standard",
    "vendor",
    "vendor_part_number",
    "notes",
)


def _has_value(value: Any) -> bool:
    return value is not None and value != ""


def _find_number_sort_key(value: Any) -> Tuple[int, Any]:
    try:
        return (0, int(value))
    except (TypeError, ValueError):
        return (1, str(value))


def _default_sort_key(row: Mapping[str, Any]) -> Tuple[Any, ...]:
    make = str(row.get("make") or "").strip().lower()
    part_number = str(row.get("part_number") or "").strip()
    description = str(row.get("description") or "").strip()
    return (make, part_number == "", part_number, description)


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def write_bom_csv(
    rows: Iterable[Mapping[str, Any]],
    path: Union[str, os.PathLike[str]],
    columns: Optional[Sequence[str]] = None,
    *,
    sort: bool = True,
    assign_find_numbers: bool = True,
    sort_key: Optional[Callable[[Mapping[str, Any]], Any]] = None,
) -> str:
    """Write ``rows`` to ``path`` as a deterministic UTF-8 LF BOM CSV.

    Parameters
    ----------
    rows:
        Iterable of row mappings (not mutated).
    path:
        Destination CSV file path. Parent directories are created if needed.
    columns:
        Explicit column order. Defaults to :data:`ASME_Y14_34_COLUMNS`.
    sort:
        When True (default), sort rows deterministically. If all rows already
        carry a ``find_number`` and no custom ``sort_key`` is given, rows are
        ordered by ``find_number``; otherwise by ``(make, part_number,
        description)`` with non-empty part numbers first.
    assign_find_numbers:
        When True (default), populate sequential 1-based ``find_number``
        values on rows that do not already define one.
    sort_key:
        Optional custom sort key callable applied when ``sort=True``.

    Returns
    -------
    str
        The serialized UTF-8 LF CSV text written to ``path``.
    """
    cols: List[str] = list(ASME_Y14_34_COLUMNS if columns is None else columns)
    copied: List[Dict[str, Any]] = [dict(r) for r in rows]

    all_have_find = bool(copied) and all(_has_value(r.get("find_number")) for r in copied)

    if sort and copied:
        if sort_key is not None:
            copied.sort(key=sort_key)
        elif all_have_find:
            copied.sort(key=lambda r: (_find_number_sort_key(r["find_number"]), _default_sort_key(r)))
        else:
            copied.sort(key=_default_sort_key)

    if assign_find_numbers:
        for idx, row in enumerate(copied, start=1):
            if not _has_value(row.get("find_number")):
                row["find_number"] = idx

    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=cols,
        extrasaction="ignore",
        lineterminator="\n",
    )
    writer.writeheader()
    for row in copied:
        writer.writerow({c: _format_cell(row.get(c)) for c in cols})

    text = buf.getvalue()
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return text
