"""Material densities for mass rollups (kg / m^3).

A BOM row's mass comes from ``BomInfo.mass_kg`` when a source knows it, or
from ``volume_mm3 x density(material)``. The density is the one in the
materials library (:mod:`cadbuildr.foundation.materials`), matched by name or
keyword, so ``"steel 8.8"``, ``"stainless steel A2"`` and ``"Beech (steamed)"``
all resolve. Unknown materials give no density: the row's mass stays unknown
and the rollup counts it under ``unknown_mass``.
"""

from __future__ import annotations

from typing import Iterator, Mapping, Optional

from cadbuildr.foundation.materials import (
    MATERIAL_LIBRARY,
    MaterialProperties,
    find_material,
    register_material,
)

__all__ = ["DENSITY_KG_M3", "density_of", "mass_from_volume", "register_density"]


def register_density(keyword: str, kg_m3: float) -> None:
    """Add or override a material keyword (checked before the built-ins)."""
    key = keyword.lower()
    register_material(MaterialProperties(key, keyword, float(kg_m3), keywords=(key,)))


def density_of(material: Optional[str]) -> Optional[float]:
    """kg / m^3 of a material name, or None when the library has no match."""
    record = find_material(material)
    return record.density if record else None


def mass_from_volume(volume_mm3: float, material: Optional[str]) -> Optional[float]:
    """kg of ``volume_mm3`` of ``material`` (None when the density is unknown)."""
    density = density_of(material)
    if density is None:
        return None
    return volume_mm3 * 1e-9 * density


class _DensityView(Mapping[str, float]):
    """Read-only ``{material: kg/m^3}`` over the materials library.

    Kept for code written against 0.2.0, where ``DENSITY_KG_M3`` was a plain
    dict. Lookups match like :func:`density_of`; to add a material call
    :func:`register_density`.
    """

    def __getitem__(self, key: str) -> float:
        density = density_of(key)
        if density is None:
            raise KeyError(key)
        return density

    def __iter__(self) -> Iterator[str]:
        return iter(MATERIAL_LIBRARY)

    def __len__(self) -> int:
        return len(MATERIAL_LIBRARY)


DENSITY_KG_M3: Mapping[str, float] = _DensityView()
