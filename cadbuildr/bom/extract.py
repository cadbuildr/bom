"""Bill-of-materials extraction from cadbuildr foundation component trees.

Traverses a ``Part`` / ``Assembly`` (or an already-converted ``PartRoot`` /
``AssemblyRoot``) into a typed parts list: identical leaf parts are grouped
by (base name, material, geometry) with quantities, and every item gets a
**stable id** — the enumerator contract that per-part fan-out tasks
(supplier sourcing, per-part quoting/CAM/drawings) key on.

Grouping needs a geometry dimension because real projects derive many
distinct parts from one generic parametric part: joinery-chair builds all
14 of its parts from a single ``beam``, so (name, material) alone collapses
back legs, rails, and stretchers into one line. The geometry signature
hashes the part's serialized DAG with placement (frames), display names,
and paint's unstable auto material-name counter neutralized — same
dimensions ⇒ same signature regardless of position in the assembly.

Output schema is versioned as ``cadbuildr-bom@1``:

    {
      "schema": "cadbuildr-bom@1",
      "root": "<root component name>",
      "total_part_count": 7,
      "unique_part_count": 3,
      "items": [
        {"id": "table_leg", "name": "table_leg", "material": "beech",
         "quantity": 4, "geometry_hash": "a1b2c3d4e5f6",
         "example_path": "table/table_leg_1"},
        ...
      ]
    }
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from typing import Any

from cadbuildr.foundation.compute_functions import (
    _convert_component_to_root,
    _finalize_root_names,
)
from cadbuildr.foundation.dag_utils import show_dag
from cadbuildr.foundation.gen.models.assembly_root import AssemblyRoot
from cadbuildr.foundation.gen.models.part_root import PartRoot

SCHEMA_ID = "cadbuildr-bom@1"

# Names auto-deduplicated by foundation get 1-based numeric suffixes
# (table_leg_1, table_leg_2); strip those to group identical parts.
_DEDUP_SUFFIX_RE = re.compile(r"_(\d+)$")


def _name_of(root: Any) -> str:
    name = getattr(root, "name", None)
    value = getattr(name, "value", None)
    return str(value) if value else "unnamed"


# paint() auto-names materials Material_<n> from a process-global counter —
# meaningless and unstable across runs. Fall back to the resolved color.
_AUTO_MATERIAL_RE = re.compile(r"^material_\d+$", re.IGNORECASE)


def _material_of(root: Any) -> str | None:
    material = getattr(root, "material", None)
    if material is None:
        return None
    name = getattr(material, "name", None)
    if name and name != "default" and not _AUTO_MATERIAL_RE.match(str(name)):
        return str(name)
    color = getattr(getattr(material, "options", None), "diffuse_color", None)
    if isinstance(color, (list, tuple)) and len(color) == 3:
        r, g, b = color
        if all(isinstance(c, (int, float)) for c in (r, g, b)):
            if max(r, g, b) <= 1.0:
                r, g, b = (round(c * 255) for c in (r, g, b))
            return "#{:02x}{:02x}{:02x}".format(
                int(r) & 255, int(g) & 255, int(b) & 255
            )
    if name and name != "default":
        return str(name)
    return None


def _base_name(name: str) -> str:
    return _DEDUP_SUFFIX_RE.sub("", name)


def _item_id(base_name: str, material: str | None) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", base_name.lower()).strip("_") or "part"
    if not material:
        return slug
    material_slug = re.sub(r"[^a-z0-9_]+", "", material.lower()) or "material"
    return f"{slug}@{material_slug}"


_GEOMETRY_HASH_CHARS = 12


def _geometry_signature(node: Any) -> str | None:
    """Placement-free content hash of a leaf part's geometry.

    Serializes the part subtree through foundation's DAG converter, then
    hashes a canonical form with the three non-geometric axes neutralized:

    - ``name`` deps (foundation's ``_1``/``_2`` dedup names),
    - frame-typed nodes (assembly placement lives on the part's frame),
    - auto material names (paint's process-global ``Material_<n>`` counter),
    - the ``library`` dep (the ``LibraryRef`` stamp: its ``source`` carries
      the library's git sha / install path, which changes on every commit
      without changing a single dimension; the inputs it records are
      already expressed by the geometry).

    Material *options* (color) stay in — a red and a blue variant of the
    same beam are different BOM lines. Returns None when the part cannot
    be serialized; callers fall back to (name, material) grouping.
    """
    try:
        dag = show_dag(node)
        nodes = dag["DAG"]
        registry = dag.get("serializableNodes", {})
        frame_types = {
            idx for name, idx in registry.items() if "frame" in str(name).lower()
        }
        memo: dict[str, Any] = {}

        def canon(node_id: Any) -> Any:
            if node_id in memo:
                return memo[node_id]
            raw = nodes.get(node_id)
            if not isinstance(raw, dict):
                return {"missing": str(node_id)}
            node_type = raw.get("type")
            if node_type in frame_types:
                out: Any = {"type": node_type, "frame": True}
                memo[node_id] = out
                return out
            deps: dict[str, Any] = {}
            for key, value in sorted(raw.get("deps", {}).items()):
                if key == "name":
                    deps[key] = "<name>"
                elif key == "library":
                    deps[key] = "<library>"
                elif isinstance(value, list):
                    deps[key] = [canon(item) for item in value]
                else:
                    deps[key] = canon(value)
            params = raw.get("params", {})
            if isinstance(params, dict) and _AUTO_MATERIAL_RE.match(
                str(params.get("name", ""))
            ):
                params = {**params, "name": "<auto>"}
            out = {"type": node_type, "params": params, "deps": deps}
            memo[node_id] = out
            return out

        blob = json.dumps(canon(dag["rootNodeId"]), sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:_GEOMETRY_HASH_CHARS]
    except Exception:  # noqa: BLE001 — a BOM must degrade, never crash the task
        return None


def to_component_root(obj: Any) -> Any:
    """Normalize any accepted input into a PartRoot/AssemblyRoot tree."""
    if isinstance(obj, (PartRoot, AssemblyRoot)):
        return _finalize_root_names(obj)
    root = _convert_component_to_root(obj)
    if root is None:
        raise TypeError(
            f"Cannot extract a BOM from {type(obj).__name__}: expected a "
            "foundation Part, Assembly, PartRoot, or AssemblyRoot"
        )
    return _finalize_root_names(root)


def extract_bom(obj: Any) -> dict[str, Any]:
    """Extract a ``cadbuildr-bom@1`` dict from a component tree."""
    root = to_component_root(obj)
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    total = 0

    def _walk(node: Any, path: tuple[str, ...]) -> None:
        nonlocal total
        name = _name_of(node)
        if isinstance(node, AssemblyRoot):
            for child in node.components:
                _walk(child, path + (name,))
            return
        total += 1
        material = _material_of(node)
        base = _base_name(name)
        base_id = _item_id(base, material)
        signature = _geometry_signature(node)
        entry = groups.setdefault(
            (base_id, signature or ""),
            {
                "id": base_id,
                "name": base,
                "material": material,
                "quantity": 0,
                "geometry_hash": signature,
                "example_path": "/".join(path + (name,)),
            },
        )
        entry["quantity"] += 1

    _walk(root, ())

    # Same (name, material) but different geometry — the generic-parametric-
    # part case (all of joinery-chair is one `beam`). Ids must stay stable
    # when a new variant appears later, so EVERY collided variant gets its
    # geometry-hash suffix (no first-wins clean id that would be stolen).
    by_base_id: dict[str, int] = {}
    for entry in groups.values():
        by_base_id[entry["id"]] = by_base_id.get(entry["id"], 0) + 1
    items = []
    for entry in groups.values():
        if by_base_id[entry["id"]] > 1 and entry["geometry_hash"]:
            entry = {**entry, "id": f"{entry['id']}-{entry['geometry_hash'][:6]}"}
        items.append(entry)
    items.sort(key=lambda item: item["id"])
    return {
        "schema": SCHEMA_ID,
        "root": _name_of(root),
        "total_part_count": total,
        "unique_part_count": len(items),
        "items": items,
    }


def bom_to_csv(bom: dict[str, Any]) -> str:
    """Render a ``cadbuildr-bom@1`` dict as CSV text."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "name", "material", "quantity", "geometry_hash", "example_path"]
    )
    for item in bom.get("items", []):
        writer.writerow(
            [
                item.get("id", ""),
                item.get("name", ""),
                item.get("material") or "",
                item.get("quantity", 0),
                item.get("geometry_hash") or "",
                item.get("example_path", ""),
            ]
        )
    return buffer.getvalue()
