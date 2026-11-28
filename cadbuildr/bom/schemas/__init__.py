"""Published JSON schemas of the BOM documents (``cadbuildr-bom@1`` / ``@2``)."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any, Dict

__all__ = ["SCHEMA_FILES", "load_schema"]

SCHEMA_FILES = {
    1: "cadbuildr-bom-1.schema.json",
    2: "cadbuildr-bom-2.schema.json",
}


def load_schema(version: int = 2) -> Dict[str, Any]:
    """The JSON schema (draft 2020-12) of ``cadbuildr-bom@<version>``."""
    if version not in SCHEMA_FILES:
        raise ValueError(
            f"no cadbuildr-bom schema version {version!r}; known: {sorted(SCHEMA_FILES)}"
        )
    text = resources.files(__name__).joinpath(SCHEMA_FILES[version]).read_text("utf-8")
    return json.loads(text)
