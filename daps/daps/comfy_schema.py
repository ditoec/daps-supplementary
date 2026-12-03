"""Static (AST) reader of ComfyUI node schemas: no import of comfy, no torch, no GPU.

Used by ``tools/extract_comfy_nodes.py`` to write ``daps/data/comfyui_nodes_8b25bbc.json`` from a
pinned ComfyUI checkout, and by :mod:`daps.nodeschema` to read the schemas of the two custom-node
packages a worker may run besides core ComfyUI: the ESJ ``KSamplerTrajectory``
(``artifact/code/comfyui_trajectory``) and ``comfyui_daps``.
"""
from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path


def _const_str(n: ast.AST) -> str | None:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def _v1_type(n: ast.AST) -> str:
    """First element of an INPUT_TYPES tuple -> type name."""
    if (s := _const_str(n)) is not None:
        return s
    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "IO":
        return n.attr                          # IO.CONDITIONING, IO.STRING
    return "COMBO"                             # a list of choices or a call producing one


def _camel_to_type(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()


def _class_defs(tree: ast.Module) -> dict[str, ast.ClassDef]:
    return {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}


def _v1_schema(cls: ast.ClassDef, classes: dict[str, ast.ClassDef]) -> dict | None:
    inputs: dict[str, dict] = {}
    outputs: list[str] | None = None
    names: list[str] | None = None
    output_node = False
    for item in cls.body:
        if isinstance(item, ast.FunctionDef) and item.name == "INPUT_TYPES":
            for node in ast.walk(item):
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                    for k, v in zip(node.value.keys, node.value.values):
                        group = _const_str(k)
                        if group not in ("required", "optional") or not isinstance(v, ast.Dict):
                            continue
                        for ik, iv in zip(v.keys, v.values):
                            name = _const_str(ik)
                            if name is None:
                                continue
                            t = _v1_type(iv.elts[0]) if isinstance(iv, ast.Tuple) and iv.elts else "COMBO"
                            inputs[name] = {"type": t, "optional": group == "optional"}
                    break
        if isinstance(item, ast.Assign):
            for t in item.targets:
                if isinstance(t, ast.Name) and t.id == "RETURN_TYPES" and isinstance(item.value, ast.Tuple):
                    outputs = [_v1_type(e) for e in item.value.elts]
                if isinstance(t, ast.Name) and t.id == "RETURN_NAMES" and isinstance(item.value, ast.Tuple):
                    names = [_const_str(e) or "" for e in item.value.elts]
                if isinstance(t, ast.Name) and t.id == "OUTPUT_NODE":
                    output_node = isinstance(item.value, ast.Constant) and item.value.value is True
    if outputs is None:  # inherited (e.g. PreviewImage(SaveImage)) or an output node
        for base in cls.bases:
            if isinstance(base, ast.Name) and base.id in classes:
                parent = _v1_schema(classes[base.id], classes)
                if parent:
                    output_node = output_node or parent["output_node"]
                    if not inputs:
                        inputs = parent["inputs"]
                    outputs = parent["outputs"]
        outputs = outputs or []
    if not inputs and not outputs:
        return None
    return {"inputs": inputs, "outputs": outputs, "output_names": names, "output_node": output_node, "api": "v1"}


def _v3_nodes(tree: ast.Module) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "Schema"):
            continue
        kw = {k.arg: k.value for k in call.keywords}
        node_id = _const_str(kw.get("node_id"))
        if node_id is None:
            continue
        inputs: dict[str, dict] = {}
        for e in getattr(kw.get("inputs"), "elts", []):
            if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "Input" \
                    and isinstance(e.func.value, ast.Attribute) and e.args:
                name = _const_str(e.args[0])
                if name is None:
                    continue
                optional = any(k.arg == "optional" and isinstance(k.value, ast.Constant) and k.value.value
                               for k in e.keywords)
                inputs[name] = {"type": _camel_to_type(e.func.value.attr), "optional": bool(optional)}
        outputs = []
        for e in getattr(kw.get("outputs"), "elts", []):
            if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "Output" \
                    and isinstance(e.func.value, ast.Attribute):
                outputs.append(_camel_to_type(e.func.value.attr))
        on = kw.get("is_output_node")
        out[node_id] = {"inputs": inputs, "outputs": outputs, "output_names": None,
                        "output_node": isinstance(on, ast.Constant) and on.value is True, "api": "v3"}
    return out


def _mapping_keys(tree: ast.Module) -> dict[str, str]:
    """NODE_CLASS_MAPPINGS = {"Name": Class, ...} -> {name: class name}."""
    res: dict[str, str] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NODE_CLASS_MAPPINGS"
                                             for t in n.targets) and isinstance(n.value, ast.Dict):
            for k, v in zip(n.value.keys, n.value.values):
                if (s := _const_str(k)) is not None:
                    res[s] = v.id if isinstance(v, ast.Name) else ""
    return res


def builtin_extra_files(nodes_py: ast.Module) -> list[str]:
    for fn in ast.walk(nodes_py):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name == "init_builtin_extra_nodes":
            for n in ast.walk(fn):
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "extras_files"
                                                     for t in n.targets):
                    return [s for e in n.value.elts if (s := _const_str(e))]
    raise RuntimeError("init_builtin_extra_nodes/extras_files not found")


def extract(root: Path) -> dict:
    nodes_tree = ast.parse((root / "nodes.py").read_text(encoding="utf-8-sig"))
    classes = _class_defs(nodes_tree)
    schemas: dict[str, dict | None] = {}
    source: dict[str, str] = {}
    for name, cname in _mapping_keys(nodes_tree).items():
        schemas[name] = _v1_schema(classes[cname], classes) if cname in classes else None
        source[name] = "nodes.py"
    for rel in builtin_extra_files(nodes_tree):
        p = root / "comfy_extras" / rel
        if not p.exists():
            continue
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        cl = _class_defs(tree)
        for name, cname in _mapping_keys(tree).items():
            schemas.setdefault(name, _v1_schema(cl[cname], cl) if cname in cl else None)
            source.setdefault(name, f"comfy_extras/{rel}")
        for name, sch in _v3_nodes(tree).items():
            schemas.setdefault(name, sch)
            source.setdefault(name, f"comfy_extras/{rel}")
    try:
        commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        commit = "unknown"
    return {
        "schema": "daps.comfyui_nodes/v1",
        "comfyui_commit": commit,
        "generated_by": "daps/tools/extract_comfy_nodes.py (static AST read; api nodes excluded)",
        "core_nodes": sorted(schemas),
        "nodes": {k: {**(v or {"inputs": None, "outputs": None}), "source": source[k]}
                  for k, v in sorted(schemas.items())},
    }




def custom_node_schemas(path: Path) -> dict[str, dict]:
    """Schemas of a V1 custom-node module (its NODE_CLASS_MAPPINGS)."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
    cl = _class_defs(tree)
    return {name: _v1_schema(cl[c], cl) for name, c in _mapping_keys(tree).items() if c in cl}
