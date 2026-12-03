"""Analysis outputs (runbook §10, item 3.14): one JSON per result family in
``daps/experiments/analysis/``, written only by analysis scripts from run IDs, read by
``paper2/tools/results_daps.py`` (paper builder) and the thesis exporter."""
from .schema import FAMILIES, SCHEMA_VERSION, SchemaError, validate, write

__all__ = ["FAMILIES", "SCHEMA_VERSION", "SchemaError", "validate", "write"]
