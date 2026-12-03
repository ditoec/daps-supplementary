#!/usr/bin/env python3
"""Read the node schemas of a pinned ComfyUI checkout statically (no import, no torch, no GPU).

    python tools/extract_comfy_nodes.py <ComfyUI checkout> [--out daps/data/comfyui_nodes_8b25bbc.json]

Get the checkout as ESJ did (artifact/code/tools/fetch_comfyui.sh), at commit
8b25bbc371b73e876996cf14c917d075d78de2ee. The tool reads

* ``nodes.py``: ``NODE_CLASS_MAPPINGS`` and each class's ``INPUT_TYPES`` / ``RETURN_TYPES`` (V1 API);
* every file named in ``init_builtin_extra_nodes`` (``comfy_extras/``): V1 classes in their
  ``NODE_CLASS_MAPPINGS``, and V3 ``io.Schema(node_id=..., inputs=[...], outputs=[...])`` nodes.

``comfy_api_nodes/`` (nodes that call paid external services) are not core for DAPS and are left
out, so they never reach the worker allowlist. The output is the core-node list (the allowlist's
ComfyUI part) and, for each node it could parse, the input names, their types and the output types.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps.comfy_schema import extract  # noqa: E402

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "daps" / "data" / "comfyui_nodes_8b25bbc.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("comfyui", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    data = extract(a.comfyui)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(data, indent=1, sort_keys=False) + "\n")
    print(f"{len(data['core_nodes'])} core nodes at {data['comfyui_commit']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
