"""The common BOM contract: what a component says about itself in a BOM.

Every CADbuildr library used to invent its own parts list (frames'
``cut_list()``, tslot's ``bom()``, electronics' ``pcb.bom()``). This module
is the one contract they all feed instead: a component contributes a
:class:`BomInfo` (part number, standard, material, cut length, mass,
vendors, cost...) and :func:`cadbuildr.bom.build_bom` merges what every
source knows into one typed row.

Sources, merged in this order (a later source overrides the fields it sets;
``None`` never erases a value):

1. **geometry** — the part name, paint material and placement-free
   geometry hash (what ``cadbuildr-bom@1`` always had);
2. **library** — the ``LibraryRef`` foundation stamps on every
   ``@part`` / ``@assembly`` instance: item id, category, standard, the
   matched configuration and the inputs;
3. **decorator** — a ``bom={...}`` keyword on ``@part`` / ``@assembly``
   whose string values are templates over the inputs
   (``"part_number": "ISO4762-{size}x{length:g}"``);
4. **producer** — an adapter registered with :func:`register_producer`
   for a library item id or a class (how ``cadbuildr-bom`` describes stdlib
   fasteners and bearings until stdlib carries the data itself);
5. **method** — the component's own ``__bom__()`` method;
6. **explicit** — :func:`set_bom` called on the instance in project code.

Units: lengths mm, mass kg, money in ``currency`` (ISO 4217 code).
"""

from __future__ import annotations

import dataclasses
import string
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple, Union

__all__ = [
    "BomContractError",
    "BomError",
    "BomInfo",
    "GRAIN",
    "PROCUREMENT",
    "UNITS",
    "VendorRef",
    "as_bom_info",
    "bom_info_of",
    "producer_for",
    "register_producer",
    "set_bom",
    "unregister_producer",
]

PROCUREMENT = ("buy", "make", "stock")
UNITS = ("pcs", "mm", "m", "g", "kg", "ml", "l", "h", "set")
GRAIN = ("length", "width")


class BomError(Exception):
    """Base class of every error cadbuildr-bom raises on purpose."""


class BomContractError(BomError, TypeError):
    """A component (or producer) returned BOM data that breaks the contract."""


@dataclass(frozen=True)
class VendorRef:
    """Where to buy one BOM line: a vendor, its SKU, a link and a price.

    ``unit_cost`` is per ``per`` (``"each"``, ``"m"`` for stock sold by the
    metre, ``"kg"``); ``pack_size`` is how many pieces one SKU buys (a pack
    of 100 screws). ``price_breaks`` are ``(min_packs, unit_cost)`` pairs:
    from ``min_packs`` packs ordered, one pack costs ``unit_cost``
    (``unit_cost`` itself is the price below the first break).
    ``lead_time_days`` is the vendor's quoted delivery time.
    """

    vendor: str
    sku: Optional[str] = None
    url: Optional[str] = None
    unit_cost: Optional[float] = None
    currency: Optional[str] = None
    per: str = "each"
    pack_size: int = 1
    price_breaks: Tuple[Tuple[float, float], ...] = ()
    lead_time_days: Optional[float] = None

    def __post_init__(self) -> None:
        if not str(self.vendor or "").strip():
            raise BomContractError("VendorRef.vendor must not be empty")
        if self.per not in ("each", "m", "kg"):
            raise BomContractError(
                f"VendorRef.per={self.per!r}: expected 'each', 'm' or 'kg'"
            )
        if not isinstance(self.pack_size, int) or self.pack_size < 1:
            raise BomContractError(
                f"VendorRef.pack_size={self.pack_size!r}: expected an integer >= 1"
            )
        for name in ("unit_cost", "lead_time_days"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, (int, float)) or value < 0):
                raise BomContractError(
                    f"VendorRef.{name}={value!r}: expected a non-negative number"
                )
        breaks = []
        for item in self.price_breaks or ():
            try:
                qty, cost = item
                qty, cost = float(qty), float(cost)
            except (TypeError, ValueError) as exc:
                raise BomContractError(
                    f"VendorRef.price_breaks: {item!r} is not a (min_packs, unit_cost) pair"
                ) from exc
            if qty < 1 or cost < 0:
                raise BomContractError(
                    f"VendorRef.price_breaks: {item!r} needs min_packs >= 1 and unit_cost >= 0"
                )
            breaks.append((qty, cost))
        object.__setattr__(self, "price_breaks", tuple(sorted(breaks)))

    def pack_cost(self, packs: float) -> Optional[float]:
        """Price of ONE pack when ``packs`` packs are ordered (price breaks
        applied), or ``None`` when the vendor gives no price."""
        cost = self.unit_cost
        for min_packs, value in self.price_breaks:
            if packs + 1e-9 >= min_packs:
                cost = value
        return cost

    def to_dict(self) -> Dict[str, Any]:
        out = {
            k: v
            for k, v in dataclasses.asdict(self).items()
            if v is not None and k != "price_breaks"
        }
        if self.price_breaks:
            out["price_breaks"] = [list(b) for b in self.price_breaks]
        return out


@dataclass(frozen=True)
class BomInfo:
    """What one component contributes to its BOM line. Every field is optional.

    Identity: ``part_number`` (catalog / manufacturer number — rows with the
    same part number are the same purchase line, whatever their geometry),
    ``designation`` (human name, "Socket head cap screw ISO 4762 M6x20"),
    ``description``, ``category`` ("Fasteners/Screws & Bolts"), ``standard``.

    Make / buy: ``procurement`` is ``"buy"`` (purchased as-is), ``"make"``
    (fabricated in-house) or ``"stock"`` (cut from bar / tube / board stock:
    set ``stock`` and ``cut_length``). ``material`` / ``finish`` / ``color``.

    Quantities: ``unit`` of one instance (``"pcs"`` by default; ``"m"`` for a
    cable run); ``quantity`` per instance (default 1 — a box of 100 screws
    modelled once can say 100).

    Sheet goods: ``cut_width`` (with ``cut_length``) makes a stock row a
    rectangular panel cut from sheet ``stock``; ``grain`` is ``"length"``
    when the panel's grain must run along its ``cut_length`` (``"width"``
    along its width, ``None`` free to rotate).

    Fabrication (optional estimates): ``process`` (``"cnc"``, ``"laser"``,
    ``"saw"``...), ``process_time_h`` per instance and ``setup_time_h`` per
    batch; :meth:`cadbuildr.bom.Bom.costed` prices them with hourly rates.
    ``settings`` is what the process needs to know about this part, whoever
    makes it: ``{"infill": "15 %", "walls": 3, "layer_mm": 0.2}`` for a
    print, ``{"bend_radius_mm": 2}`` for a bend.

    Mass: ``mass_kg`` per instance, or ``volume_mm3`` to let the material's
    density give it; ``mass_source`` says how it was obtained (``"catalog"``,
    ``"estimate"``, ``"computed"``).

    Purchasing: ``vendors`` (:class:`VendorRef`), ``unit_cost`` +
    ``currency`` for a known price.

    Structure: ``explode=False`` on an assembly makes it ONE line (a bought
    motor unit, a kit) instead of its parts; ``exclude=True`` leaves the
    component out (reference geometry, phantom assemblies). ``ref`` is a
    per-instance reference designator (``R1``, ``M3``); rows list them.

    ``extra`` carries library-specific fields (end cuts, footprint...); they
    are kept on the row under ``extra``.
    """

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
    process: Optional[str] = None
    process_time_h: Optional[float] = None
    setup_time_h: Optional[float] = None
    lead_time_days: Optional[float] = None
    unit: Optional[str] = None
    quantity: Optional[float] = None
    mass_kg: Optional[float] = None
    volume_mm3: Optional[float] = None
    mass_source: Optional[str] = None
    unit_cost: Optional[float] = None
    currency: Optional[str] = None
    vendors: Tuple[VendorRef, ...] = ()
    ref: Optional[str] = None
    notes: Optional[str] = None
    explode: Optional[bool] = None
    exclude: Optional[bool] = None
    settings: Mapping[str, Any] = field(default_factory=dict)
    extra: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.procurement is not None and self.procurement not in PROCUREMENT:
            raise BomContractError(
                f"BomInfo.procurement={self.procurement!r}: expected one of {PROCUREMENT}"
            )
        if self.unit is not None and self.unit not in UNITS:
            raise BomContractError(
                f"BomInfo.unit={self.unit!r}: expected one of {UNITS}"
            )
        if self.grain is not None and self.grain not in GRAIN:
            raise BomContractError(
                f"BomInfo.grain={self.grain!r}: expected one of {GRAIN} or None"
            )
        for name in (
            "cut_length",
            "cut_width",
            "mass_kg",
            "volume_mm3",
            "unit_cost",
            "quantity",
            "process_time_h",
            "setup_time_h",
            "lead_time_days",
        ):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, (int, float)) or value < 0):
                raise BomContractError(
                    f"BomInfo.{name}={value!r}: expected a non-negative number"
                )
        vendors = tuple(_vendor_ref(v) for v in (self.vendors or ()))
        object.__setattr__(self, "vendors", vendors)
        for key, value in dict(self.settings or {}).items():
            if not isinstance(key, str) or not isinstance(value, (str, int, float)):
                raise BomContractError(
                    f"BomInfo.settings[{key!r}]={value!r}: expected a name and a text or number"
                )
        object.__setattr__(self, "settings", dict(self.settings or {}))
        object.__setattr__(self, "extra", dict(self.extra or {}))

    def merged(self, other: Optional["BomInfo"]) -> "BomInfo":
        """``self`` updated with every field ``other`` sets (vendors,
        ``settings`` and ``extra`` accumulate)."""
        if other is None:
            return self
        updates: Dict[str, Any] = {}
        for f in dataclasses.fields(self):
            if f.name in ("vendors", "settings", "extra"):
                continue
            value = getattr(other, f.name)
            if value is not None:
                updates[f.name] = value
        vendors = list(self.vendors)
        for v in other.vendors:
            # The same page is the same offer, whatever each source calls the shop.
            same = next(
                (i for i, w in enumerate(vendors) if v.url and w.url == v.url), None
            )
            if same is not None:
                said = v.to_dict()
                if v.pack_size == 1:  # the default: nothing said
                    del said["pack_size"]
                vendors[same] = VendorRef(**{**vendors[same].to_dict(), **said})
            elif (v.vendor, v.sku) not in {(w.vendor, w.sku) for w in vendors}:
                vendors.append(v)
        updates["vendors"] = tuple(vendors)
        updates["settings"] = {**self.settings, **other.settings}
        updates["extra"] = {**self.extra, **other.extra}
        return dataclasses.replace(self, **updates)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in dataclasses.fields(self):
            value = getattr(self, f.name)
            if f.name == "vendors":
                if value:
                    out["vendors"] = [v.to_dict() for v in value]
            elif f.name in ("settings", "extra"):
                if value:
                    out[f.name] = dict(value)
            elif value is not None:
                out[f.name] = value
        return out


def _vendor_ref(value: Any) -> VendorRef:
    if isinstance(value, VendorRef):
        return value
    if isinstance(value, Mapping):
        known = {f.name for f in dataclasses.fields(VendorRef)}
        unknown = sorted(set(value) - known)
        if unknown:
            raise BomContractError(
                f"VendorRef: unknown field(s) {unknown}; known fields: {sorted(known)}"
            )
        data = dict(value)
        if "price_breaks" in data:
            data["price_breaks"] = tuple(tuple(b) for b in data["price_breaks"])
        return VendorRef(**data)
    raise BomContractError(
        f"vendors: expected VendorRef or dict entries, got {type(value).__name__}"
    )


_FIELDS = {f.name for f in dataclasses.fields(BomInfo)}


def as_bom_info(value: Any, *, where: str = "BOM data") -> Optional[BomInfo]:
    """Normalize ``None`` / :class:`BomInfo` / a mapping into a ``BomInfo``.

    Unknown mapping keys raise :class:`BomContractError` (a typo like
    ``partnumber`` would otherwise vanish silently).
    """
    if value is None or isinstance(value, BomInfo):
        return value
    if isinstance(value, Mapping):
        unknown = sorted(set(value) - _FIELDS)
        if unknown:
            raise BomContractError(
                f"{where}: unknown BOM field(s) {unknown}; known fields: {sorted(_FIELDS)}"
            )
        return BomInfo(**dict(value))
    raise BomContractError(
        f"{where}: expected a BomInfo, a dict or None, got {type(value).__name__}"
    )


# --------------------------------------------------------------------------- #
# Explicit per-instance data
# --------------------------------------------------------------------------- #

_EXPLICIT_ATTR = "_bom_info"


def set_bom(
    component: Any, info: Union[BomInfo, Mapping[str, Any], None] = None, **fields: Any
) -> Any:
    """Attach BOM data to one Part / Assembly instance; returns the component.

    ``set_bom(leg, stock="45x45 beech", cut_length=720, procurement="stock")``.
    Repeated calls merge. This is the project-code way to annotate parts
    without subclassing.
    """
    data = getattr(component, "__dict__", None)
    if data is None:
        raise BomContractError(
            f"set_bom: {type(component).__name__} cannot carry BOM data"
        )
    info = as_bom_info(info, where="set_bom") or BomInfo()
    if fields:
        info = info.merged(as_bom_info(fields, where="set_bom"))
    current = data.get(_EXPLICIT_ATTR)
    data[_EXPLICIT_ATTR] = current.merged(info) if current is not None else info
    return component


def explicit_bom_of(component: Any) -> Optional[BomInfo]:
    data = getattr(component, "__dict__", None)
    return data.get(_EXPLICIT_ATTR) if data else None


# --------------------------------------------------------------------------- #
# Producers (adapters registered for library items / classes)
# --------------------------------------------------------------------------- #

# fn(component, library: dict | None) -> BomInfo | dict | None
Producer = Callable[[Any, Optional[Dict[str, Any]]], Any]

_PRODUCERS: Dict[Any, Producer] = {}


def register_producer(key: Union[str, type], fn: Optional[Producer] = None) -> Any:
    """Register a BOM producer for a library item id (``"stdlib:HexNut"``)
    or a class (matched along the MRO). Usable as a decorator.

    The producer is called ``fn(component, library)`` where ``library`` is
    the stamp record (``{"item", "inputs", "configuration", ...}``) or
    ``None``, and returns a :class:`BomInfo`, a dict, or ``None``.
    """

    def wrap(f: Producer) -> Producer:
        _PRODUCERS[key] = f
        return f

    return wrap(fn) if fn is not None else wrap


def unregister_producer(key: Union[str, type]) -> None:
    _PRODUCERS.pop(key, None)


def producer_for(
    component: Any, library: Optional[Dict[str, Any]]
) -> Optional[Producer]:
    item = (library or {}).get("item")
    if item and item in _PRODUCERS:
        return _PRODUCERS[item]
    for cls in type(component).__mro__ if component is not None else ():
        if cls in _PRODUCERS:
            return _PRODUCERS[cls]
    return None


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #


class _Formatter(string.Formatter):
    def get_value(self, key: Any, args: Any, kwargs: Any) -> Any:
        if isinstance(key, str):
            if key not in kwargs:
                raise KeyError(key)
            return kwargs[key]
        return super().get_value(key, args, kwargs)


def _format_templates(
    template: Mapping[str, Any], inputs: Mapping[str, Any], where: str
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in template.items():
        if isinstance(value, str):
            try:
                value = _Formatter().format(value, **inputs)
            except (KeyError, IndexError, ValueError) as exc:
                raise BomContractError(
                    f"{where}: cannot fill BOM template {key}={value!r} from inputs "
                    f"{sorted(inputs)}: {exc}"
                ) from exc
        out[key] = value
    return out


def _call(fn: Callable[..., Any], *args: Any, where: str) -> Optional[BomInfo]:
    try:
        value = fn(*args)
    except BomError:
        raise
    except Exception as exc:
        raise BomContractError(f"{where} failed: {type(exc).__name__}: {exc}") from exc
    return as_bom_info(value, where=where)


def _library_item(library: Optional[Dict[str, Any]]) -> Any:
    if not library or not library.get("item"):
        return None
    try:
        from cadbuildr.foundation.library import find_item

        return find_item(library["item"])
    except Exception:  # registry unavailable: the stamp alone still works
        return None


def bom_info_of(
    component: Any, library: Optional[Dict[str, Any]] = None
) -> Tuple[BomInfo, Tuple[str, ...]]:
    """Merge the library, decorator, producer, method and explicit sources
    of one component. Returns ``(info, sources)`` where ``sources`` names
    every source that contributed (provenance, shown on BOM rows)."""
    info = BomInfo()
    sources = []
    label = type(component).__name__ if component is not None else "component"
    item = _library_item(library)
    if library:
        lib = BomInfo(
            category=(item.category or None) if item is not None else None,
            standard=item.standard if item is not None else None,
            designation=_library_designation(item, library),
            description=item.description if item is not None else None,
        )
        info = info.merged(lib)
        sources.append("library")
        template = (item.extra or {}).get("bom") if item is not None else None
        if template:
            inputs = dict(library.get("inputs") or {})
            info = info.merged(
                as_bom_info(
                    _format_templates(template, inputs, f"@{item.kind}({item.id}).bom"),
                    where=f"@{item.kind}({item.id}).bom",
                )
            )
            sources.append("decorator")
    producer = producer_for(component, library)
    if producer is not None:
        produced = _call(
            producer, component, library, where=f"BOM producer for {label}"
        )
        if produced is not None:
            info = info.merged(produced)
            sources.append("producer")
    method = getattr(component, "__bom__", None) if component is not None else None
    if callable(method):
        produced = _call(method, where=f"{label}.__bom__()")
        if produced is not None:
            info = info.merged(produced)
            sources.append("method")
    explicit = explicit_bom_of(component) if component is not None else None
    if explicit is not None:
        info = info.merged(explicit)
        sources.append("explicit")
    return info, tuple(sources)


def _library_designation(item: Any, library: Dict[str, Any]) -> Optional[str]:
    if item is None:
        return None
    configuration = library.get("configuration")
    if configuration and configuration != "Default":
        return f"{item.name} ({configuration})"
    inputs = library.get("inputs") or {}
    shown = [
        f"{k}={v}"
        for k, v in inputs.items()
        if isinstance(v, (str, int, float)) and not isinstance(v, bool)
    ]
    return f"{item.name} ({', '.join(shown)})" if shown else item.name
