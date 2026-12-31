"""``build_bom``: the typed, metadata-rich BOM (schema ``cadbuildr-bom@2``).

``cadbuildr-bom@1`` (:func:`cadbuildr.bom.extract_bom`) answers "which
distinct parts, how many": name, material, geometry hash. ``@2`` keeps that
grouping and ids for geometry-only parts and adds what every source of the
common contract (:mod:`cadbuildr.bom.contract`) knows: part numbers and
standards from library items, cut lengths for stock, mass, vendors, cost,
where-used — and groups purchased parts by **part number** (an M6x20 screw
with and without a modelled thread is one purchase line).

    bom = build_bom(assembly)
    bom.to_markdown(); bom.to_csv(); bom.to_xlsx("bom.xlsx")
    bom.totals()            # mass + cost rollup
    bom.rollup("category")  # per-category counts / mass / cost
    bom.cut_list(); bom.nest({"2020 aluminium extrusion": [1000, 2000]})
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from cadbuildr.foundation.gen.models.assembly_root import AssemblyRoot

from .contract import BomContractError, BomInfo, VendorRef, as_bom_info, bom_info_of
from .extract import (
    _base_name,
    _geometry_signature,
    _item_id,
    _material_of,
    _name_of,
    to_component_root,
)
from .materials import mass_from_volume

__all__ = ["SCHEMA_ID_V2", "Bom", "BomRow", "build_bom", "library_record_of"]

SCHEMA_ID_V2 = "cadbuildr-bom@2"

_SOURCE_COMPONENT_ATTR = "_source_component"
_LINES_ATTR = "_bom_lines"


def _source_of(root: Any) -> Any:
    return getattr(root, _SOURCE_COMPONENT_ATTR, None)


def library_record_of(root: Any) -> Optional[Dict[str, Any]]:
    """The library stamp of a converted root: ``{"item", "inputs",
    "configuration", ...}``, from the live component when there is one, else
    parsed from the root's ``LibraryRef`` (a root rebuilt from a DAG)."""
    source = _source_of(root)
    if source is not None:
        try:
            from cadbuildr.foundation.library import stamp_of

            record = stamp_of(source)
            if record:
                return record
        except Exception:  # pragma: no cover - library package always ships
            pass
    ref = getattr(root, "library", None)
    if ref is None:
        return None

    def value(name: str) -> Any:
        param = getattr(ref, name, None)
        return getattr(param, "value", None) if param is not None else None

    try:
        inputs = json.loads(value("inputs") or "{}")
    except ValueError:
        inputs = {}
    return {
        "item": value("item"),
        "module": value("module"),
        "cls": value("cls"),
        "inputs": inputs,
        "configuration": value("configuration"),
    }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"


def _number(value: float) -> Union[int, float]:
    return int(value) if float(value).is_integer() else round(float(value), 6)


@dataclass
class BomRow:
    """One BOM line (``quantity`` instances of the same thing)."""

    id: str
    name: str
    quantity: float
    unit: str = "pcs"
    part_number: Optional[str] = None
    designation: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    standard: Optional[str] = None
    procurement: Optional[str] = None
    material: Optional[str] = None
    finish: Optional[str] = None
    color: Optional[str] = None
    stock: Optional[str] = None
    cut_length: Optional[float] = None
    cut_width: Optional[float] = None
    grain: Optional[str] = None
    mass_kg: Optional[float] = None
    mass_source: Optional[str] = None
    unit_cost: Optional[float] = None
    currency: Optional[str] = None
    cost_source: Optional[str] = None
    material_cost: Optional[float] = None
    process: Optional[str] = None
    process_time_h: Optional[float] = None
    setup_time_h: Optional[float] = None
    process_cost: Optional[float] = None
    lead_time_days: Optional[float] = None
    vendors: Tuple[VendorRef, ...] = ()
    refs: Tuple[str, ...] = ()
    notes: Optional[str] = None
    library: Optional[Dict[str, Any]] = None
    geometry_hash: Optional[str] = None
    example_path: str = ""
    where_used: Dict[str, float] = field(default_factory=dict)
    sources: Tuple[str, ...] = ()
    settings: Dict[str, Any] = field(default_factory=dict)
    # Box around one piece in its own axes, mm. The geometry has to be meshed
    # to know it, so `cadbuildr artifact bom` fills it in, with the files.
    size: Optional[Tuple[float, float, float]] = None
    files: Tuple[str, ...] = ()
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """The best human name: designation, else part number, else name."""
        return self.designation or self.part_number or self.name

    @property
    def vendor(self) -> Optional[VendorRef]:
        """The preferred vendor: the first one with a SKU, else the first."""
        for v in self.vendors:
            if v.sku:
                return v
        return self.vendors[0] if self.vendors else None

    @property
    def lead_time(self) -> Optional[float]:
        """Days until this line can be on the bench: the row's own
        ``lead_time_days``, else the preferred vendor's."""
        if self.lead_time_days is not None:
            return self.lead_time_days
        v = self.vendor
        return v.lead_time_days if v is not None else None

    @property
    def total_mass_kg(self) -> Optional[float]:
        return None if self.mass_kg is None else self.mass_kg * self.quantity

    @property
    def total_cost(self) -> Optional[float]:
        return None if self.unit_cost is None else self.unit_cost * self.quantity

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "quantity": _number(self.quantity),
            "unit": self.unit,
        }
        for key in (
            "part_number",
            "designation",
            "description",
            "category",
            "standard",
            "procurement",
            "material",
            "finish",
            "color",
            "stock",
            "cut_length",
            "cut_width",
            "grain",
            "mass_kg",
            "mass_source",
            "unit_cost",
            "currency",
            "cost_source",
            "material_cost",
            "process",
            "process_time_h",
            "setup_time_h",
            "process_cost",
            "lead_time_days",
            "notes",
        ):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        if self.total_mass_kg is not None:
            out["total_mass_kg"] = self.total_mass_kg
        if self.total_cost is not None:
            out["total_cost"] = self.total_cost
        if self.vendors:
            out["vendors"] = [v.to_dict() for v in self.vendors]
        if self.refs:
            out["refs"] = list(self.refs)
        if self.library:
            out["library"] = self.library
        out["geometry_hash"] = self.geometry_hash
        out["example_path"] = self.example_path
        out["where_used"] = {k: _number(v) for k, v in self.where_used.items()}
        out["sources"] = list(self.sources)
        if self.settings:
            out["settings"] = dict(self.settings)
        if self.size:
            out["size"] = list(self.size)
        if self.files:
            out["files"] = list(self.files)
        if self.extra:
            out["extra"] = self.extra
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BomRow":
        """Rebuild a row from :meth:`to_dict` output (derived totals are
        recomputed, not read)."""
        from .contract import _vendor_ref

        known = {f.name for f in dataclasses.fields(cls)}
        kwargs = {
            k: v
            for k, v in data.items()
            if k in known
            and k not in ("vendors", "refs", "sources", "where_used", "size", "files")
        }
        kwargs["vendors"] = tuple(_vendor_ref(v) for v in data.get("vendors") or ())
        kwargs["refs"] = tuple(data.get("refs") or ())
        kwargs["sources"] = tuple(data.get("sources") or ())
        kwargs["where_used"] = dict(data.get("where_used") or {})
        kwargs["size"] = tuple(data["size"]) if data.get("size") else None
        kwargs["files"] = tuple(data.get("files") or ())
        kwargs["settings"] = dict(data.get("settings") or {})
        kwargs["extra"] = dict(data.get("extra") or {})
        return cls(**kwargs)


@dataclass
class Bom:
    """A built BOM: rows plus the operations on them (exports, rollups,
    cut list, nesting, pricing). Rows are sorted by id."""

    root: str
    rows: List[BomRow]
    total_part_count: int
    warnings: List[str] = field(default_factory=list)
    #: every assembly path in model order (depth first), for the indented BOM
    assembly_order: List[str] = field(default_factory=list)

    # -- lookup ----------------------------------------------------------- #
    def __iter__(self):
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def row(self, row_id: str) -> BomRow:
        for r in self.rows:
            if r.id == row_id:
                return r
        raise KeyError(f"no BOM row {row_id!r}; rows: {[r.id for r in self.rows]}")

    def filter(
        self, predicate: Optional[Callable[[BomRow], bool]] = None, **equals: Any
    ) -> "Bom":
        """Rows matching ``predicate`` and every ``field=value`` given
        (``bom.filter(procurement="buy")``)."""
        rows = [
            r
            for r in self.rows
            if (predicate is None or predicate(r))
            and all(getattr(r, k) == v for k, v in equals.items())
        ]
        return dataclasses.replace(self, rows=rows)

    # -- rollups ------------------------------------------------------------ #
    def totals(self) -> Dict[str, Any]:
        """Mass and cost of everything: ``{"mass_kg", "unknown_mass": [ids],
        "cost": {currency: amount}, "unknown_cost": [ids], "lines", "pieces"}``."""
        return _rollup(self.rows)

    def rollup(
        self, by: Union[str, Callable[[BomRow], str]] = "category"
    ) -> Dict[str, Dict[str, Any]]:
        """Totals per group. ``by``: a row field (``"category"``,
        ``"procurement"``, ``"material"``, ``"stock"``), ``"top_category"``
        (first level of the category path), ``"assembly"`` (the root's
        direct sub-assembly each instance sits in) or a callable."""
        groups: "OrderedDict[str, List[BomRow]]" = OrderedDict()
        if by == "assembly":
            return self._rollup_by_assembly()
        for r in self.rows:
            if callable(by):
                key = by(r)
            elif by == "top_category":
                key = (r.category or "Uncategorized").split("/", 1)[0]
            else:
                key = getattr(r, by)
            groups.setdefault(str(key) if key is not None else "(none)", []).append(r)
        return {k: _rollup(v) for k, v in sorted(groups.items())}

    def _rollup_by_assembly(self) -> Dict[str, Dict[str, Any]]:
        groups: Dict[str, List[BomRow]] = {}
        for r in self.rows:
            for parent, qty in r.where_used.items():
                parts = parent.split("/")
                key = parts[1] if len(parts) > 1 else "(root)"
                groups.setdefault(key, []).append(dataclasses.replace(r, quantity=qty))
        merged: Dict[str, List[BomRow]] = {}
        for key, rows in groups.items():
            by_id: "OrderedDict[str, BomRow]" = OrderedDict()
            for r in rows:
                if r.id in by_id:
                    by_id[r.id] = dataclasses.replace(
                        by_id[r.id], quantity=by_id[r.id].quantity + r.quantity
                    )
                else:
                    by_id[r.id] = r
            merged[key] = list(by_id.values())
        return {k: _rollup(v) for k, v in sorted(merged.items())}

    # -- stock -------------------------------------------------------------- #
    def cut_list(self):
        """Stock rows (``stock`` + ``cut_length``) grouped into cut pieces."""
        from .cutlist import cut_list

        return cut_list(self.rows)

    def nest(
        self,
        stock_lengths: Union[
            float, Sequence[float], Mapping[str, Union[float, Sequence[float]]]
        ],
        kerf: float = 3.0,
        trim: float = 0.0,
        method: str = "auto",
    ):
        """Plan the cut list onto purchasable bars (see :func:`cadbuildr.bom.nest_cuts`)."""
        from .cutlist import nest_bom

        return nest_bom(self, stock_lengths, kerf=kerf, trim=trim, method=method)

    def panel_list(self):
        """Sheet-goods rows (``stock`` + ``cut_length`` + ``cut_width``)
        grouped into panels (see :mod:`cadbuildr.bom.sheets`)."""
        from .sheets import panel_list

        return panel_list(self.rows)

    def nest_sheets(
        self,
        sheets: Mapping[str, Any],
        kerf: float = 3.0,
        margin: float = 0.0,
    ):
        """Plan the panel list onto stock sheets: ``{stock: Sheet | (L, W)
        | [(L, W), ...]}`` (see :func:`cadbuildr.bom.nest_panels`)."""
        from .sheets import nest_bom_sheets

        return nest_bom_sheets(self, sheets, kerf=kerf, margin=margin)

    # -- costing ------------------------------------------------------------ #
    def costed(
        self,
        rates: Optional[Mapping[str, float]] = None,
        *,
        material_prices: Any = None,
        currency: str = "EUR",
        fx: Optional[Mapping[str, float]] = None,
        batch: int = 1,
    ) -> "Bom":
        """A copy with material and process cost estimates on make / stock
        rows (see :func:`cadbuildr.bom.costing.apply_costing`)."""
        from .costing import apply_costing

        return apply_costing(
            self,
            rates=rates,
            material_prices=material_prices,
            currency=currency,
            fx=fx,
            batch=batch,
        )

    def converted(self, currency: str, fx: Mapping[str, float]) -> "Bom":
        """A copy with every priced row in ``currency``; ``fx`` maps an ISO
        code to its value in ``currency`` (``{"USD": 0.92}`` for EUR).
        Rates are passed in, never fetched."""
        from .costing import convert_currency

        return convert_currency(self, currency, fx)

    def rollup_tree(self) -> Dict[str, Any]:
        """Totals per sub-assembly, nested like the model tree (see
        :func:`cadbuildr.bom.costing.rollup_tree`)."""
        from .costing import rollup_tree

        return rollup_tree(self)

    # -- procurement -------------------------------------------------------- #
    def procurement(self, builds: int = 1):
        """The purchase view: lines grouped by vendor with order quantities
        rounded up to pack sizes and price breaks applied (see
        :mod:`cadbuildr.bom.procurement`)."""
        from .procurement import procurement_view

        return procurement_view(self, builds=builds)

    def issues(self) -> List[Dict[str, Any]]:
        """Sourcing / data issues as foundation check issues (unpriced
        lines, buy lines without vendor SKU, rows without material...)."""
        from .checks import bom_issues

        return bom_issues(self)

    # -- pricing / links -------------------------------------------------- #
    def priced(self, book: Any) -> "Bom":
        """A copy with ``unit_cost`` / ``currency`` filled from a
        :class:`cadbuildr.bom.PriceBook` (or any ``row -> Price | None``)."""
        from .pricing import apply_prices

        return apply_prices(self, book)

    def with_links(self, *vendors: str) -> "Bom":
        """A copy whose rows carry a search link per named vendor template
        (``bom.with_links("misumi", "digikey")``)."""
        from .pricing import add_search_links

        return add_search_links(self, vendors)

    # -- exports ------------------------------------------------------------ #
    def to_dict(self) -> Dict[str, Any]:
        out = {
            "schema": SCHEMA_ID_V2,
            "root": self.root,
            "total_part_count": self.total_part_count,
            "unique_part_count": len(self.rows),
            "totals": self.totals(),
            "items": [r.to_dict() for r in self.rows],
        }
        if self.warnings:
            out["warnings"] = list(self.warnings)
        return out

    def to_json(self, indent: Optional[int] = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Bom":
        """Load a ``cadbuildr-bom@2`` document (``to_dict`` / ``to_json``
        output, e.g. a promoted ``bom.json``) without the model."""
        if data.get("schema") != SCHEMA_ID_V2:
            raise BomContractError(
                f"Bom.from_dict: expected schema {SCHEMA_ID_V2!r}, got {data.get('schema')!r}"
            )
        return cls(
            root=str(data.get("root", "")),
            rows=[BomRow.from_dict(r) for r in data.get("items") or []],
            total_part_count=int(data.get("total_part_count", 0)),
            warnings=list(data.get("warnings") or []),
        )

    @classmethod
    def from_json(cls, text: str) -> "Bom":
        return cls.from_dict(json.loads(text))

    def to_html(self, path: Optional[str] = None, **sections: Any) -> str:
        from .export import to_html

        return to_html(self, path, **sections)

    def to_pdf(self, path: Optional[str] = None, *, builds: int = 1) -> bytes:
        from .export import to_pdf

        return to_pdf(self, path, builds=builds)

    def to_csv(self, columns: Optional[Sequence[str]] = None) -> str:
        from .export import to_csv

        return to_csv(self, columns)

    def to_markdown(
        self, columns: Optional[Sequence[str]] = None, totals: bool = True
    ) -> str:
        from .export import to_markdown

        return to_markdown(self, columns, totals=totals)

    def to_xlsx(self, path: Optional[str] = None, *, engine: str = "auto") -> bytes:
        from .export import to_xlsx

        return to_xlsx(self, path, engine=engine)

    def export(self, fmt: str, path: Optional[str] = None) -> Union[str, bytes]:
        from .export import export

        return export(self, fmt, path)


def _rollup(rows: Iterable[BomRow]) -> Dict[str, Any]:
    rows = list(rows)
    mass = 0.0
    unknown_mass: List[str] = []
    cost: Dict[str, float] = {}
    unknown_cost: List[str] = []
    pieces = 0.0
    for r in rows:
        if r.unit == "pcs":
            pieces += r.quantity
        if r.total_mass_kg is None:
            unknown_mass.append(r.id)
        else:
            mass += r.total_mass_kg
        if r.total_cost is None:
            unknown_cost.append(r.id)
        else:
            currency = r.currency or "?"
            cost[currency] = cost.get(currency, 0.0) + r.total_cost
    return {
        "lines": len(rows),
        "pieces": _number(pieces),
        "mass_kg": round(mass, 6),
        "unknown_mass": unknown_mass,
        "cost": {k: round(v, 4) for k, v in sorted(cost.items())},
        "unknown_cost": unknown_cost,
    }


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #


@dataclass
class _Group:
    key: Tuple[Any, ...]
    base_id: str
    row: BomRow


def _library_summary(record: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not record or not record.get("item"):
        return None
    out = {"item": record["item"]}
    if record.get("configuration"):
        out["configuration"] = record["configuration"]
    if record.get("inputs"):
        out["inputs"] = record["inputs"]
    return out


def _mass(
    info: BomInfo, material: Optional[str]
) -> Tuple[Optional[float], Optional[str]]:
    if info.mass_kg is not None:
        return float(info.mass_kg), info.mass_source or "declared"
    if info.volume_mm3 is not None:
        mass = mass_from_volume(info.volume_mm3, material)
        if mass is not None:
            return mass, info.mass_source or "computed"
    return None, None


def _sku_of(info: BomInfo) -> Optional[Tuple[str, str]]:
    for v in info.vendors:
        if v.sku:
            return v.vendor, v.sku
    return None


def _stock_designation(info: BomInfo) -> Optional[str]:
    if not info.stock or info.cut_length is None:
        return None
    if info.cut_width is not None:
        return f"{info.stock}, {info.cut_length:g} x {info.cut_width:g} mm"
    return f"{info.stock}, {info.cut_length:g} mm"


def _unit_cost(info: BomInfo) -> Tuple[Optional[float], Optional[str]]:
    if info.unit_cost is not None:
        return float(info.unit_cost), info.currency
    for v in info.vendors:
        if v.unit_cost is not None and v.per == "each":
            return v.unit_cost / max(v.pack_size, 1), v.currency
    return None, None


def _contained_lines(source: Any) -> List[BomInfo]:
    """Non-geometric lines a component carries: :func:`add_bom_line` lines
    and the rows its ``__bom_lines__()`` method returns (a part's contents:
    the motor, seals and screws inside a sealed joint housing). Libraries
    implement the method without depending on cadbuildr-bom."""
    if source is None:
        return []
    out = list((getattr(source, "__dict__", {}) or {}).get(_LINES_ATTR, []))
    method = getattr(source, "__bom_lines__", None)
    if callable(method):
        rows = method()
        if not isinstance(rows, (list, tuple)):
            raise BomContractError(
                f"{type(source).__name__}.__bom_lines__() must return a list, "
                f"got {type(rows).__name__}"
            )
        for i, row in enumerate(rows):
            info = as_bom_info(
                row, where=f"{type(source).__name__}.__bom_lines__()[{i}]"
            )
            if info is None or not (info.part_number or info.designation):
                raise BomContractError(
                    f"{type(source).__name__}.__bom_lines__()[{i}]: a line needs a "
                    "part_number or a designation"
                )
            out.append(info)
    return out


def build_bom(obj: Any, *, explode_purchased: bool = False) -> Bom:
    """Build the ``cadbuildr-bom@2`` BOM of a Part / Assembly (or a root).

    ``explode_purchased``: descend into assemblies whose BOM data says
    ``explode=False`` (normally one line each).

    Raises :class:`cadbuildr.bom.BomContractError` when a component's BOM
    data breaks the contract (it names the component and the field).
    """
    root = to_component_root(obj)
    groups: "OrderedDict[Tuple[Any, ...], _Group]" = OrderedDict()
    total = 0
    warnings: List[str] = []

    def add(
        key: Tuple[Any, ...],
        base_id: str,
        make_row: Callable[[], BomRow],
        qty: float,
        parent: str,
        ref: Optional[str],
        vendors: Tuple[VendorRef, ...] = (),
    ) -> None:
        group = groups.get(key)
        if group is None:
            group = groups[key] = _Group(key, base_id, make_row())
        row = group.row
        have = {(v.vendor, v.sku) for v in row.vendors}
        extra_vendors = tuple(v for v in vendors if (v.vendor, v.sku) not in have)
        if extra_vendors:
            # Identical items found elsewhere in the tree with another
            # vendor offer: keep every offer on the one merged line.
            row.vendors = row.vendors + extra_vendors
        row.quantity += qty
        row.where_used[parent] = row.where_used.get(parent, 0) + qty
        if ref:
            row.refs = row.refs + (ref,)

    def leaf(
        node: Any,
        path: Tuple[str, ...],
        info: BomInfo,
        sources: Tuple[str, ...],
        record: Optional[Dict[str, Any]],
        is_assembly: bool,
    ) -> None:
        nonlocal total
        total += 1
        name = _name_of(node)
        base = _base_name(name)
        material = info.material
        if material is None:
            painted = _material_of(node)
            # A paint colour is a material only for geometry-identified rows;
            # on a part-numbered or stock row it is rendering noise.
            if not (
                painted and painted.startswith("#") and (info.part_number or info.stock)
            ):
                material = painted
        signature = None if is_assembly else _geometry_signature(node)
        unit = info.unit or "pcs"
        per_instance = float(info.quantity) if info.quantity is not None else 1.0
        parent = "/".join(path)
        if info.part_number:
            key: Tuple[Any, ...] = ("pn", info.part_number, unit)
            base_id = _slug(info.part_number)
        elif info.stock and info.cut_length is not None:
            length = round(float(info.cut_length), 1)
            # Same stock + length but different ends (miter vs square) split
            # on the geometry hash, and the colliding ids get its suffix.
            key = ("stock", info.stock, length, material, signature or "")
            base_id = f"{_slug(info.stock)}-l{length:g}"
            if info.cut_width is not None:
                width = round(float(info.cut_width), 1)
                key = key + (width,)
                base_id += f"-w{width:g}"
        elif _sku_of(info):
            vendor, sku = _sku_of(info)
            key = ("sku", vendor, sku, unit)
            base_id = _slug(f"{vendor}-{sku}")
        elif is_assembly:
            lib = _library_summary(record)
            key = (
                "asm",
                _item_id(base, material),
                json.dumps(lib, sort_keys=True, default=str),
            )
            base_id = _item_id(base, material)
        else:
            key = ("geo", _item_id(base, material), signature or "")
            base_id = _item_id(base, material)
        mass, mass_source = _mass(info, material)
        cost, currency = _unit_cost(info)

        def make_row() -> BomRow:
            return BomRow(
                id=base_id,
                name=base,
                quantity=0,
                unit=unit,
                part_number=info.part_number,
                designation=info.designation or _stock_designation(info),
                description=info.description,
                category=info.category,
                standard=info.standard,
                procurement=info.procurement,
                material=material,
                finish=info.finish,
                color=info.color,
                stock=info.stock,
                cut_length=info.cut_length,
                cut_width=info.cut_width,
                grain=info.grain,
                mass_kg=mass,
                mass_source=mass_source,
                unit_cost=cost,
                currency=currency,
                cost_source="declared" if cost is not None else None,
                process=info.process,
                process_time_h=info.process_time_h,
                setup_time_h=info.setup_time_h,
                lead_time_days=info.lead_time_days,
                vendors=info.vendors,
                notes=info.notes,
                library=_library_summary(record),
                geometry_hash=signature,
                example_path="/".join(path + (name,)),
                sources=("geometry",) + sources,
                settings=dict(info.settings),
                extra=dict(info.extra),
            )

        add(key, base_id, make_row, per_instance, parent, info.ref, info.vendors)

    def lines_of(node: Any, path: Tuple[str, ...]) -> None:
        source = _source_of(node)
        for info in _contained_lines(source):
            label = info.part_number or info.designation
            unit = info.unit or "pcs"
            key = ("line", label, unit)
            base_id = _slug(label)
            mass, mass_source = _mass(info, info.material)
            cost, currency = _unit_cost(info)

            def make_row(
                info: BomInfo = info,
                base_id: str = base_id,
                unit: str = unit,
                mass=mass,
                mass_source=mass_source,
                cost=cost,
                currency=currency,
            ) -> BomRow:
                return BomRow(
                    id=base_id,
                    name=base_id,
                    quantity=0,
                    unit=unit,
                    part_number=info.part_number,
                    designation=info.designation,
                    description=info.description,
                    category=info.category,
                    standard=info.standard,
                    procurement=info.procurement or "buy",
                    material=info.material,
                    finish=info.finish,
                    color=info.color,
                    stock=info.stock,
                    cut_length=info.cut_length,
                    cut_width=info.cut_width,
                    grain=info.grain,
                    mass_kg=mass,
                    mass_source=mass_source,
                    unit_cost=cost,
                    currency=currency,
                    cost_source="declared" if cost is not None else None,
                    process=info.process,
                    process_time_h=info.process_time_h,
                    setup_time_h=info.setup_time_h,
                    lead_time_days=info.lead_time_days,
                    vendors=info.vendors,
                    notes=info.notes,
                    example_path="/".join(path),
                    sources=("line",),
                    settings=dict(info.settings),
                    extra=dict(info.extra),
                )

            add(
                key,
                base_id,
                make_row,
                float(info.quantity if info.quantity is not None else 1),
                "/".join(path),
                info.ref,
                info.vendors,
            )

    def walk(node: Any, path: Tuple[str, ...]) -> None:
        record = library_record_of(node)
        info, sources = bom_info_of(_source_of(node), record)
        if info.exclude:
            return
        if isinstance(node, AssemblyRoot):
            if info.explode is False and not explode_purchased:
                leaf(node, path, info, sources, record, True)
                return
            here = path + (_name_of(node),)
            order.append("/".join(here))
            for child in node.components:
                walk(child, here)
            lines_of(node, here)
            return
        leaf(node, path, info, sources, record, False)
        lines_of(node, path)

    order: List[str] = []
    walk(root, ())
    if not groups:
        warnings.append("the BOM is empty: every component is excluded")

    # Same id from different keys (geometry variants of one name, a part
    # number slug equal to a part name...): every colliding row gets a
    # stable suffix — the geometry hash when there is one, else a key hash.
    by_id: Dict[str, int] = {}
    for g in groups.values():
        by_id[g.base_id] = by_id.get(g.base_id, 0) + 1
    rows: List[BomRow] = []
    for g in groups.values():
        row = g.row
        if by_id[g.base_id] > 1:
            suffix = (
                row.geometry_hash
                or hashlib.sha256(json.dumps(g.key, default=str).encode()).hexdigest()
            )
            row.id = f"{g.base_id}-{suffix[:6]}"
        row.quantity = _number(row.quantity)
        rows.append(row)
    rows.sort(key=lambda r: r.id)
    ids = [r.id for r in rows]
    if len(set(ids)) != len(ids):  # pragma: no cover - defensive
        raise BomContractError(f"duplicate BOM row ids: {ids}")
    return Bom(
        root=_name_of(root), rows=rows, total_part_count=total, warnings=warnings,
        assembly_order=order,
    )
