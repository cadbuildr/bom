import pytest

from cadbuildr.bom import bom_to_csv, extract_bom
from cadbuildr.foundation import (
    Assembly,
    Extrusion,
    Part,
    Point,
    Rectangle,
    Sketch,
)


class Plank(Part):
    def __init__(
        self, width: float = 20.0, length: float = 100.0, thickness: float = 5.0
    ):
        super().__init__()
        sketch = Sketch(self.xy())
        shape = Rectangle.from_center_and_sides(Point(sketch, 0, 0), width, length)
        self.add_operation(Extrusion([shape], thickness))


class Cube(Part):
    def __init__(self, size: float = 10.0):
        super().__init__()
        sketch = Sketch(self.xy())
        shape = Rectangle.from_center_and_sides(Point(sketch, 0, 0), size, size)
        self.add_operation(Extrusion([shape], size))


class Stack(Assembly):
    def __init__(self):
        super().__init__()
        for _ in range(3):
            self.add_component(Plank())
        self.add_component(Cube())


def test_extract_bom_groups_identical_parts():
    bom = extract_bom(Stack())
    assert bom["schema"] == "cadbuildr-bom@1"
    assert bom["total_part_count"] == 4
    assert bom["unique_part_count"] == 2
    by_id = {item["id"]: item for item in bom["items"]}
    assert by_id["plank"]["quantity"] == 3
    assert by_id["cube"]["quantity"] == 1
    # Grouped items collapse foundation's dedup suffixes back to a base name.
    assert by_id["plank"]["name"] == "plank"


def test_extract_bom_single_part():
    bom = extract_bom(Cube())
    assert bom["total_part_count"] == 1
    assert bom["items"][0]["id"] == "cube"


def test_item_ids_are_stable_across_runs():
    first = extract_bom(Stack())
    second = extract_bom(Stack())
    assert [i["id"] for i in first["items"]] == [i["id"] for i in second["items"]]


def test_nested_assemblies_are_traversed():
    class Shelf(Assembly):
        def __init__(self):
            super().__init__()
            self.add_component(Stack())
            self.add_component(Plank())

    bom = extract_bom(Shelf())
    assert bom["total_part_count"] == 5
    by_id = {item["id"]: item for item in bom["items"]}
    assert by_id["plank"]["quantity"] == 4
    # Paths keep the assembly breadcrumb for traceability.
    assert "/" in by_id["cube"]["example_path"]


def test_material_splits_groups():
    class PaintedPair(Assembly):
        def __init__(self):
            super().__init__()
            painted = Cube()
            painted.paint("red")
            self.add_component(painted)
            self.add_component(Cube())

    bom = extract_bom(PaintedPair())
    ids = sorted(item["id"] for item in bom["items"])
    # paint("red") resolves to a color-derived material label (auto material
    # names are unstable); unpainted stays material-less.
    assert ids == ["cube", "cube@ff0000"]
    by_id = {item["id"]: item for item in bom["items"]}
    assert by_id["cube@ff0000"]["material"] == "#ff0000"


def test_csv_rendering():
    text = bom_to_csv(extract_bom(Stack()))
    lines = text.strip().splitlines()
    assert lines[0] == "id,name,material,quantity,geometry_hash,example_path"
    assert len(lines) == 3


def test_parametric_variants_split_with_stable_hash_suffixed_ids():
    # The joinery-chair case: every part derives from one generic parametric
    # part, so (name, material) alone would collapse distinct dimensions.
    class PlankPair(Assembly):
        def __init__(self):
            super().__init__()
            self.add_component(Plank(length=100.0))
            self.add_component(Plank(length=100.0))
            self.add_component(Plank(length=200.0))

    bom = extract_bom(PlankPair())
    assert bom["total_part_count"] == 3
    assert bom["unique_part_count"] == 2
    quantities = sorted(item["quantity"] for item in bom["items"])
    assert quantities == [1, 2]
    # Colliding variants ALL get the geometry-hash suffix (no first-wins
    # clean id whose meaning would change when a new variant appears).
    for item in bom["items"]:
        assert item["id"].startswith("plank-")
        assert item["geometry_hash"]
        assert item["id"] == f"plank-{item['geometry_hash'][:6]}"
    # And the ids are reproducible across extractions.
    again = extract_bom(PlankPair())
    assert [i["id"] for i in again["items"]] == [i["id"] for i in bom["items"]]


def test_identical_parts_share_geometry_hash_despite_placement():
    # Same dims at different assembly positions must group: the signature
    # neutralizes frames (placement), names, and auto material counters.
    bom = extract_bom(Stack())
    by_id = {item["id"]: item for item in bom["items"]}
    assert by_id["plank"]["quantity"] == 3
    assert by_id["plank"]["geometry_hash"] != by_id["cube"]["geometry_hash"]


def test_rejects_non_components():
    with pytest.raises(TypeError):
        extract_bom(42)
