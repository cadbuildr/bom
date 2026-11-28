"""Built-in BOM producers for libraries that do not carry BOM data yet.

Importing :mod:`cadbuildr.bom` registers them; they are keyed by library
item id, so they never import the library they describe.
"""

from . import stdlib  # noqa: F401  (registers the stdlib producers)

__all__ = ["stdlib"]
