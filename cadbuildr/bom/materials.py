"""Material densities for mass rollups (kg / m^3, nominal handbook values).

A BOM row's mass comes from ``BomInfo.mass_kg`` when a source knows it, or
from ``volume_mm3 x density(material)``. Material names are matched by their
first known keyword, so ``"steel 8.8"``, ``"stainless steel A2"`` and
``"Beech (steamed)"`` all resolve. Unknown materials give no density: the
row's mass stays unknown and the rollup counts it under ``unknown_mass``.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

__all__ = ["DENSITY_KG_M3", "density_of", "mass_from_volume", "register_density"]

# Most specific keywords first: "stainless steel" must win over "steel".
DENSITY_KG_M3: Dict[str, float] = {
    "stainless": 8000.0,
    "chrome steel": 7830.0,
    "cast iron": 7200.0,
    "steel": 7850.0,
    "aluminium": 2700.0,
    "aluminum": 2700.0,
    "brass": 8500.0,
    "bronze": 8800.0,
    "copper": 8960.0,
    "titanium": 4430.0,
    "zinc": 7140.0,
    "pla": 1240.0,
    "petg": 1270.0,
    "abs": 1040.0,
    "nylon": 1140.0,
    "pom": 1410.0,
    "acetal": 1410.0,
    "polycarbonate": 1200.0,
    "acrylic": 1180.0,
    "rubber": 1100.0,
    "plywood": 600.0,
    "mdf": 750.0,
    "oak": 750.0,
    "beech": 720.0,
    "walnut": 640.0,
    "maple": 700.0,
    "ash": 680.0,
    "birch": 670.0,
    "pine": 500.0,
    "spruce": 450.0,
    "glass": 2500.0,
}


def register_density(keyword: str, kg_m3: float) -> None:
    """Add or override a material keyword (checked before the built-ins)."""
    if kg_m3 <= 0:
        raise ValueError(f"density for {keyword!r} must be positive, got {kg_m3}")
    global DENSITY_KG_M3
    DENSITY_KG_M3 = {keyword.lower(): float(kg_m3), **DENSITY_KG_M3}


def density_of(material: Optional[str]) -> Optional[float]:
    """kg / m^3 of a material name, or None when no keyword matches."""
    if not material:
        return None
    text = " " + re.sub(r"[^a-z0-9]+", " ", material.lower()) + " "
    for keyword, density in DENSITY_KG_M3.items():
        if f" {keyword} " in text:
            return density
    return None


def mass_from_volume(volume_mm3: float, material: Optional[str]) -> Optional[float]:
    """kg of ``volume_mm3`` of ``material`` (None when the density is unknown)."""
    density = density_of(material)
    if density is None:
        return None
    return volume_mm3 * 1e-9 * density
