#!/usr/bin/env python3
"""Extract entitycore ``*Create`` schema properties from the OpenAPI spec.

Writes a compact JSON snapshot used by ``tests/unit/test_server_schema_contract.py``.
For each ``<Name>Create`` schema it keeps, per property, whether it is required,
nullable, and has a default.
"""

import argparse
import json
import sys
import urllib.request
from pathlib import Path


def _is_nullable(prop: dict) -> bool:
    if prop.get("type") == "null":
        return True
    return any(option.get("type") == "null" for option in prop.get("anyOf", []))


def extract(spec: dict) -> dict:
    """Return ``{schema_name: {property: {required, nullable, has_default}}}``."""
    result = {}
    for name, schema in sorted(spec["components"]["schemas"].items()):
        if not name.endswith("Create"):
            continue
        required = set(schema.get("required", []))
        result[name] = {
            prop_name: {
                "required": prop_name in required,
                "nullable": _is_nullable(prop),
                "has_default": "default" in prop,
            }
            for prop_name, prop in sorted(schema.get("properties", {}).items())
        }
    return result


def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="OpenAPI JSON URL or file path")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.source.startswith(("http://", "https://")):
        with urllib.request.urlopen(args.source, timeout=60) as response:  # noqa: S310
            spec = json.load(response)
    else:
        spec = json.loads(Path(args.source).read_text())
    args.output.write_text(json.dumps(extract(spec), indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
