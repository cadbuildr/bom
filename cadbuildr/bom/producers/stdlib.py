"""BOM producers for ``cadbuildr-stdlib`` — the first producers of the contract.

Registered by library item id (``"stdlib:DIN912Screw"``), so importing this
module never imports stdlib: a project without stdlib pays nothing. Each
producer reads the instance's library stamp (``library["inputs"]``) and the
dimensions the part keeps as attributes.

* Fasteners get an ISO part number (``ISO4762-M6x20``) — purchase identity
  ignores ``with_thread``, so modelled and plain screws share one line —
  material ``steel`` and an *estimated* mass (shank + head cylinders, hex
  prism for nuts, annulus for washers; ``mass_source="estimate"``).
* Bearings, linear bearings, motors and pulleys are bought by designation.
* Rods, shafts, threaded rod, lead screws, tubes and extrusions are
  ``procurement="stock"`` with ``stock`` + ``cut_length`` so they reach the
  cut list and nesting.

Adoption: when stdlib carries this data itself (a ``bom=`` decorator
template or ``__bom__``), delete the matching producer here — the
decorator / method sources win over producers anyway.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

from ..contract import BomInfo, register_producer

__all__ = ["STDLIB_PRODUCERS"]

STEEL = "steel"
STEEL_DENSITY_KG_MM3 = 7850.0e-9


def _inputs(library: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return dict((library or {}).get("inputs") or {})


def _num(value: Any) -> str:
    return f"{float(value):g}"


def _get(component: Any, name: str, default: Any = None) -> Any:
    try:
        return getattr(component, name)
    except AttributeError:
        return default


def _steel_mass(volume_mm3: float) -> float:
    return volume_mm3 * STEEL_DENSITY_KG_MM3


def _screw_mass(component: Any) -> Optional[float]:
    r = _get(component, "body_radius")
    L = _get(component, "body_height")
    R = _get(component, "head_radius")
    k = _get(component, "head_height")
    if None in (r, L, R, k):
        return None
    return _steel_mass(math.pi * r * r * L + math.pi * R * R * k)


# (class, ISO number, short name) — ISO number is the purchase standard.
_SCREWS = {
    "DIN912Screw": ("ISO4762", "Socket head cap screw"),
    "ButtonHeadSocketScrew": ("ISO7380", "Button head socket screw"),
    "CountersunkSocketScrew": ("ISO10642", "Countersunk socket screw"),
    "CheeseHeadSlottedScrew": ("ISO1207", "Cheese head slotted screw"),
    "CountersunkSlottedScrew": ("ISO2009", "Countersunk slotted screw"),
}


def _screw_producer(iso: str, label: str):
    def produce(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
        i = _inputs(library)
        size, length = i.get("size"), i.get("length")
        pn = f"{iso}-{size}x{_num(length)}"
        return BomInfo(
            part_number=pn,
            designation=f"{label} {iso[:3]} {iso[3:]} {size}x{_num(length)}",
            procurement="buy",
            material=STEEL,
            mass_kg=_screw_mass(component),
            mass_source="estimate",
        )

    return produce


def _hex_bolt(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    size, length = i.get("size"), i.get("length")
    # ISO 4017 = fully threaded (grip 0), ISO 4014 = partially threaded.
    iso = "ISO4017" if not i.get("grip_length") else "ISO4014"
    return BomInfo(
        part_number=f"{iso}-{size}x{_num(length)}",
        designation=f"Hex bolt ISO {iso[3:]} {size}x{_num(length)}",
        procurement="buy",
        material=STEEL,
        mass_kg=_screw_mass(component),
        mass_source="estimate",
    )


def _wood_screw(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    gauge, length = i.get("gauge"), i.get("length")
    return BomInfo(
        part_number=f"WOODSCREW-{gauge}x{_num(length)}",
        designation=f"Wood screw #{gauge} x {_num(length)} mm, countersunk",
        procurement="buy",
        material=STEEL,
        mass_kg=_screw_mass(component),
        mass_source="estimate",
    )


_NUTS = {
    "HexNut": ("ISO4032", "Hex nut"),
    "ISO4032Nut": ("ISO4032", "Hex nut"),
    "ThinNut": ("ISO4035", "Thin hex nut"),
    "NylonLockNut": ("ISO10511", "Nylon insert lock nut"),
    "SquareNut": ("DIN557", "Square nut"),
    "WingNut": ("DIN315", "Wing nut"),
}


def _nut_producer(std: str, label: str):
    def produce(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
        size = _inputs(library).get("size")
        s = _get(component, "width_across_flats")
        m = _get(component, "thickness")
        d = _get(component, "nominal_diameter")
        mass = None
        if std.startswith("ISO") and None not in (s, m, d):
            hex_area = math.sqrt(3) / 2 * s * s
            mass = _steel_mass((hex_area - math.pi * (d / 2) ** 2) * m)
        name = std[:3] + " " + std[3:]
        return BomInfo(
            part_number=f"{std}-{size}",
            designation=f"{label} {name} {size}",
            procurement="buy",
            material=STEEL,
            mass_kg=mass,
            mass_source="estimate" if mass is not None else None,
        )

    return produce


_WASHERS = {
    "DIN125Washer": ("ISO7089", "Flat washer"),
    "ISO7090Washer": ("ISO7090", "Flat washer, chamfered"),
    "FenderWasher": ("ISO7093", "Fender washer"),
    "SplitLockWasher": ("DIN127B", "Split lock washer"),
}


def _washer_producer(std: str, label: str):
    def produce(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
        size = _inputs(library).get("size")
        R = _get(component, "outer_radius")
        r = _get(component, "inner_radius")
        t = _get(component, "thickness")
        mass = None
        if None not in (R, r, t):
            mass = _steel_mass(math.pi * (R * R - r * r) * t)
        name = std[:3] + " " + std[3:]
        return BomInfo(
            part_number=f"{std}-{size}",
            designation=f"{label} {name} {size}",
            procurement="buy",
            material=STEEL,
            mass_kg=mass,
            mass_source="estimate" if mass is not None else None,
        )

    return produce


def _rod_volume(component: Any, radius_attr: str = "radius") -> Optional[float]:
    r = _get(component, radius_attr)
    L = _get(component, "length")
    return None if None in (r, L) else math.pi * r * r * float(L)


def _threaded_rod(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    size = i.get("size") or f"M{_num(i.get('diameter'))}"
    length = float(_get(component, "length", i.get("length")))
    volume = _rod_volume(component)
    return BomInfo(
        part_number=f"DIN975-{size}x{_num(length)}",
        designation=f"Threaded rod DIN 975 {size} cut to {_num(length)} mm",
        procurement="stock",
        stock=f"Threaded rod DIN 975 {size}",
        cut_length=length,
        material=STEEL,
        mass_kg=None if volume is None else _steel_mass(volume),
        mass_source="estimate",
    )


def _smooth_rod(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    d = _num(_get(component, "diameter", _inputs(library).get("diameter")))
    length = float(_get(component, "length"))
    r = float(d) / 2
    return BomInfo(
        designation=f"Smooth rod Ø{d} h6, {_num(length)} mm",
        procurement="stock",
        stock=f"Smooth rod Ø{d} h6",
        cut_length=length,
        material="chrome steel",
        volume_mm3=math.pi * r * r * length,
        mass_source="estimate",
    )


def _shaft(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    d, length = float(i.get("diameter")), float(i.get("length"))
    return BomInfo(
        designation=f"Shaft Ø{_num(d)} h6, {_num(length)} mm",
        procurement="stock",
        stock=f"Round bar Ø{_num(d)} h6",
        cut_length=length,
        material=STEEL,
        volume_mm3=math.pi * (d / 2) ** 2 * length,
        mass_source="estimate",
    )


def _lead_screw(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    length = float(_get(component, "length", _inputs(library).get("length")))
    return BomInfo(
        designation=f"Lead screw Tr8x8 (P2), {_num(length)} mm",
        procurement="stock",
        stock="Lead screw Tr8x8 (P2)",
        cut_length=length,
        material="stainless steel",
        volume_mm3=math.pi * 4.0 * 4.0 * length,
        mass_source="estimate",
    )


def _lead_nut(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    return BomInfo(
        part_number="T8-NUT-FLANGED",
        designation="Flanged lead screw nut T8 (Tr8x8)",
        procurement="buy",
        material="brass",
    )


def _round_tube(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    od = float(_get(component, "outer_diameter"))
    wall = float(_get(component, "wall"))
    length = float(_get(component, "length"))
    ri = od / 2 - wall
    return BomInfo(
        designation=f"Round tube Ø{_num(od)} x {_num(wall)}, {_num(length)} mm",
        procurement="stock",
        stock=f"Round tube Ø{_num(od)} x {_num(wall)}",
        cut_length=length,
        material=STEEL,
        volume_mm3=math.pi * ((od / 2) ** 2 - ri * ri) * length,
        mass_source="estimate",
    )


def _extrusion(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    series = str(_get(component, "series_name", _inputs(library).get("series")))
    length = float(_get(component, "length"))
    return BomInfo(
        designation=f"Aluminium extrusion {series} (6 mm slot), {_num(length)} mm",
        procurement="stock",
        stock=f"{series} aluminium extrusion",
        cut_length=length,
        material="aluminium",
    )


def _ball_bearing(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    model = _inputs(library).get("model")
    d = 2 * float(_get(component, "bore_radius"))
    D = 2 * float(_get(component, "outer_radius"))
    B = float(_get(component, "width"))
    return BomInfo(
        part_number=f"{model}-2Z",
        designation=f"Deep groove ball bearing {model}-2Z ({_num(d)}x{_num(D)}x{_num(B)})",
        procurement="buy",
        material="chrome steel",
    )


def _linear_bearing(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    model = _inputs(library).get("model")
    return BomInfo(
        part_number=str(model),
        designation=f"Linear ball bearing {model}",
        procurement="buy",
        material="chrome steel",
    )


def _stepper(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    frame = str(i.get("frame"))
    body = _num(i.get("body_length"))
    return BomInfo(
        part_number=f"{frame}-{body}",
        designation=f"{frame[:4]} {frame[4:]} stepper motor, {body} mm body",
        category="Actuators/Stepper Motors",
        procurement="buy",
    )


def _gt2_pulley(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    teeth, bore, belt = i.get("teeth"), _num(i.get("bore")), _num(i.get("belt_width"))
    return BomInfo(
        part_number=f"GT2-{teeth}T-B{bore}-W{belt}",
        designation=f"GT2 timing pulley {teeth}T, bore {bore} mm, {belt} mm belt",
        procurement="buy",
        material="aluminium",
    )


def _coupling(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    a, b, length = _num(i.get("bore_a")), _num(i.get("bore_b")), _num(i.get("length"))
    return BomInfo(
        part_number=f"CLAMP-COUPLING-{a}x{b}-L{length}",
        designation=f"Clamp shaft coupling {a} x {b} mm, L{length}",
        procurement="buy",
        material="aluminium",
    )


def _tslot_nut(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    size = _inputs(library).get("size")
    return BomInfo(
        part_number=f"TNUT-6-{size}",
        designation=f"T-slot nut {size}, 6 mm slot (2020 series)",
        procurement="buy",
        material=STEEL,
    )


def _spur_gear(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    i = _inputs(library)
    m, z, b, w = (
        _num(i.get("module")),
        i.get("teeth"),
        _num(i.get("bore")),
        _num(i.get("face_width")),
    )
    return BomInfo(
        part_number=f"SPUR-M{m}-Z{z}-B{b}-W{w}",
        designation=f"Spur gear module {m}, {z} teeth, bore {b} mm, face {w} mm",
        procurement="buy",
    )


def _made(component: Any, library: Optional[Dict[str, Any]]) -> BomInfo:
    """Fabricated stdlib parts (plates, spacers, carriages): made in-house."""
    return BomInfo(procurement="make")


_MADE = (
    "GearboxPlate",
    "Spacer",
    "MotorMount",
    "Carriage",
    "GantryCarriage",
    "RodEndPlate",
)


STDLIB_PRODUCERS: Dict[str, Any] = {
    **{f"stdlib:{cls}": _made for cls in _MADE},
    **{f"stdlib:{cls}": _screw_producer(*spec) for cls, spec in _SCREWS.items()},
    **{f"stdlib:{cls}": _nut_producer(*spec) for cls, spec in _NUTS.items()},
    **{f"stdlib:{cls}": _washer_producer(*spec) for cls, spec in _WASHERS.items()},
    "stdlib:HexBolt": _hex_bolt,
    "stdlib:WoodScrew": _wood_screw,
    "stdlib:ThreadedRod": _threaded_rod,
    "stdlib:MetricThreadedRod": _threaded_rod,
    "stdlib:SmoothRod": _smooth_rod,
    "stdlib:Shaft": _shaft,
    "stdlib:LeadScrewT8": _lead_screw,
    "stdlib:LeadScrewNutT8": _lead_nut,
    "stdlib:RoundTube": _round_tube,
    "stdlib:AluExtrusion": _extrusion,
    "stdlib:DeepGrooveBearing": _ball_bearing,
    "stdlib:LinearBearing": _linear_bearing,
    "stdlib:StepperMotor": _stepper,
    "stdlib:GT2Pulley": _gt2_pulley,
    "stdlib:ClampCoupling": _coupling,
    "stdlib:TSlotNut": _tslot_nut,
    "stdlib:SpurGear": _spur_gear,
}

for _item, _fn in STDLIB_PRODUCERS.items():
    register_producer(_item, _fn)
