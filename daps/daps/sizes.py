"""Nominal hand-off sizes from tensor shapes, for planning before profiles exist.

These are computed from the workflow's own parameters (resolution, batch, encoder type) and the
fixed tensor layouts of ComfyUI at the pinned commit, not measured. Measured output sizes from
``profile.py`` (runbook 3.3) replace them when a profile file is given. Unknown shapes return
None and the caller must supply a size.
"""
from __future__ import annotations

from .dag import DAG

F32 = 4
# text-encoder output (tokens, width) and pooled width by checkpoint family
ENCODER = {"sdxl": ((77, 2048), 1280), "sdxl_refiner": ((77, 1280), 1280), "sd15": ((77, 768), None),
           "flux": ((256, 4096), 768)}
LATENT_CHANNELS = {"EmptyLatentImage": 4, "EmptySD3LatentImage": 16, "EmptyFlux2LatentImage": 128}


def _family(dag: DAG, nid: str) -> str:
    files = [f for _, f in dag.model_files_of(nid)]
    joined = " ".join(files).lower()
    if "flux" in joined or "t5xxl" in joined:
        return "flux"
    if "refiner" in joined:
        return "sdxl_refiner"
    if "xl" in joined:
        return "sdxl"
    return "sd15"


def shapes(dag: DAG) -> dict[tuple[str, int], tuple]:
    """(node, slot) -> (kind, shape) for the outputs whose shape follows from the workflow."""
    out: dict[tuple[str, int], tuple] = {}
    for nid in dag.topo_order():
        n = dag.nodes[nid]
        c, ct = n.consts, n.class_type
        src = {e.input: out.get((e.src, e.slot)) for e in dag.pred(nid)}
        if ct in LATENT_CHANNELS:
            out[(nid, 0)] = ("LATENT", (c.get("batch_size", 1), LATENT_CHANNELS[ct], c["height"] // 8, c["width"] // 8))
        elif ct == "EmptyImage":
            out[(nid, 0)] = ("IMAGE", (c.get("batch_size", 1), c["height"], c["width"], 3))
        elif ct in ("KSampler", "KSamplerAdvanced", "KSamplerTrajectory") and src.get("latent_image"):
            out[(nid, 0)] = src["latent_image"]
        elif ct == "LatentUpscaleBy" and src.get("samples"):
            b, ch, h, w = src["samples"][1]
            s = c["scale_by"]
            out[(nid, 0)] = ("LATENT", (b, ch, round(h * s), round(w * s)))
        elif ct == "VAEDecode" and src.get("samples"):
            b, ch, h, w = src["samples"][1]
            out[(nid, 0)] = ("IMAGE", (b, h * 8, w * 8, 3))
        elif ct == "VAEEncode" and src.get("pixels"):
            b, h, w, _ = src["pixels"][1]
            out[(nid, 0)] = ("LATENT", (b, 4, h // 8, w // 8))
        elif ct in ("Canny", "ImageCompositeMasked") and (src.get("image") or src.get("destination")):
            out[(nid, 0)] = src.get("image") or src.get("destination")
        elif ct == "ImageUpscaleWithModel" and src.get("image"):
            b, h, w, ch = src["image"][1]
            files = [f.lower() for _, f in dag.model_files_of(nid)]
            s = 4 if any("x4" in f or "4x" in f for f in files) else 2 if any("x2" in f or "2x" in f for f in files) else None
            if s:
                out[(nid, 0)] = ("IMAGE", (b, h * s, w * s, ch))
        elif ct in ("CLIPTextEncode", "CLIPTextEncodeSDXLRefiner", "CLIPTextEncodeSDXL", "CLIPTextEncodeFlux"):
            (tok, width), pooled = ENCODER[_family(dag, nid)]
            out[(nid, 0)] = ("CONDITIONING", ((1, tok, width), (1, pooled) if pooled else None))
    return out


def nbytes(kind_shape: tuple | None) -> int | None:
    if kind_shape is None:
        return None
    kind, shape = kind_shape
    if kind == "CONDITIONING":
        cond, pooled = shape
        n = 1
        for s in cond:
            n *= s
        p = 1
        for s in (pooled or (0,)):
            p *= s
        return (n + (p if pooled else 0)) * F32
    n = 1
    for s in shape:
        n *= s
    return n * F32


def edge_bytes(dag: DAG) -> dict[tuple[str, int], int | None]:
    return {k: nbytes(v) for k, v in shapes(dag).items()}
