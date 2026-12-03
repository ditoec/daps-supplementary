"""dag.py (runbook 3.1) and the W1-W5 workflows: parse, tensor kinds, co-location, round trip."""
import json
import re

import pytest

from daps import dag as D
from daps import nodeschema, paths, workloads

ART = paths.ARTIFACT


@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
def test_all_five_parse_with_pinned_core_nodes(wid):
    g = workloads.load(wid)
    reg = nodeschema.registry()
    for n in g.nodes.values():
        assert n.class_type in reg
        # only core ComfyUI at 8b25bbc plus the ESJ sampler node
        assert reg[n.class_type].origin == "core" or n.class_type == "KSamplerTrajectory"
    assert g.outputs(), "every workflow has an output node"
    assert len(g.topo_order()) == len(g.nodes)


@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
def test_round_trip_is_identical(wid):
    wf = workloads.template(wid)
    assert D.DAG.from_api(wf).to_api() == wf
    assert json.dumps(D.DAG.from_api(wf).to_api()) == json.dumps(wf)   # order kept too


def _edge(g, src, dst, inp):
    (e,) = [e for e in g.edges if e.src == src and e.dst == dst and e.input == inp]
    return e


def test_w1_edge_kinds_and_colocation():
    g = workloads.load("W1")
    expect = {("4", "3", "model"): ("MODEL", True), ("4", "6", "clip"): ("CLIP", True),
              ("4", "8", "vae"): ("VAE", True), ("6", "3", "positive"): ("CONDITIONING", False),
              ("5", "3", "latent_image"): ("LATENT", False), ("3", "8", "samples"): ("LATENT", False),
              ("8", "9", "images"): ("IMAGE", False)}
    for (s, d, i), (kind, col) in expect.items():
        e = _edge(g, s, d, i)
        assert (e.kind, e.colocate) == (kind, col)
    assert len(g.edges) == 9


@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
def test_every_model_clip_vae_edge_is_colocation(wid):
    g = workloads.load(wid)
    for e in g.edges:
        if e.kind in ("MODEL", "CLIP", "VAE", "CONTROL_NET", "UPSCALE_MODEL"):
            assert e.colocate, e
        if e.kind in ("LATENT", "IMAGE", "MASK", "CONDITIONING"):
            assert not e.colocate, e


def test_controlnet_conditioning_is_not_transferable():
    g = workloads.load("W4")
    e = _edge(g, "21", "3", "positive")
    assert e.kind == D.CONTROL_KIND and e.colocate
    assert not _edge(g, "6", "23", "positive").colocate      # plain conditioning for the 2nd pass
    groups = g.colocation_groups()
    assert frozenset({"21", "3"}) in groups                    # ControlNet apply travels with its sampler
    assert "4" not in set().union(*groups)                     # loaders are replicated, not placed


def test_loaders_models_and_roles():
    g = workloads.load("W5")
    assert g.nodes["10"].model_files == [("diffusion_models", "flux1-schnell.safetensors")]
    assert set(g.nodes["11"].model_files) == {("text_encoders", "t5xxl_fp16.safetensors"),
                                              ("text_encoders", "clip_l.safetensors")}
    assert g.model_files_of("3") == [("diffusion_models", "flux1-schnell.safetensors")]
    assert g.samplers() == ["3"] and g.nodes["3"].is_sampler
    w4 = workloads.load("W4")
    assert ("upscale_models", "RealESRGAN_x4plus.pth") in w4.model_files_of("26")
    assert not w4.nodes["1"].replicable          # the committed input image is a hand-off source
    assert w4.nodes["4"].replicable


def test_w3_is_wide():
    g = workloads.load("W3")
    assert len(g.samplers()) == 4
    # with loaders replicated, the four branches are independent placement units
    assert len([grp for grp in g.colocation_groups() if any(g.nodes[n].is_sampler for n in grp)]) == 4


def test_w1_matches_esj_w1():
    """W1 is the ESJ workload: SDXL base 1.0 at the ESJ file name, Euler / normal, 30 steps,
    cfg 7.0, 1024x1024, empty negative (trajver.pilot gen defaults as the wp2 scripts call it)."""
    models = json.loads((ART / "experiments" / "configs" / "models.json").read_text())["models"]
    sdxl = [m for m in models if m["repo"] == "stabilityai/stable-diffusion-xl-base-1.0"][0]
    pilot = (ART / "code" / "trajver" / "pilot.py").read_text()
    default = lambda name: re.search(rf'"--{name}",[^)]*default=([^,)]+)', pilot).group(1).strip("\"'")  # noqa: E731
    lib = (ART / "code" / "tools" / "workloads" / "wp2_lib.sh").read_text()
    assert "res=1024" in lib and "--steps 30" in lib and "--negative" not in lib
    w = workloads.template("W1")
    assert w["4"]["inputs"]["ckpt_name"] == sdxl["filename"]
    s = w["3"]["inputs"]
    assert w["3"]["class_type"] == "KSamplerTrajectory"
    assert s["steps"] == 30 == int(default("steps"))
    assert s["cfg"] == float(default("cfg"))
    assert s["sampler_name"] == default("sampler") == "euler"
    assert s["scheduler"] == "normal"
    assert w["5"]["inputs"]["width"] == w["5"]["inputs"]["height"] == int(default("res"))
    assert w["7"]["inputs"]["text"] == default("negative") == ""


def test_instantiate_fills_prompt_seed_job():
    wf = workloads.instantiate("W3", ["a", "b", "c", "d"], seed=7, job_id="j1")
    assert [wf[f"{k}1"]["inputs"]["text"] for k in range(1, 5)] == ["a", "b", "c", "d"]
    assert [wf[f"{k}3"]["inputs"]["seed"] for k in range(1, 5)] == [7, 8, 9, 10]
    assert wf["13"]["inputs"]["job_id"] == "j1-n13"
    assert wf["7"]["inputs"]["text"] == ""
    w2 = workloads.instantiate("W2", "x", 3, "j2")
    assert w2["15"]["inputs"]["text"] == "x" and w2["10"]["inputs"]["seed"] == 3
    D.DAG.from_api(w2)


def test_parse_errors():
    w = workloads.template("W1")
    bad = json.loads(json.dumps(w))
    bad["8"]["inputs"]["samples"] = ["6", 0]                  # CONDITIONING into a LATENT input
    with pytest.raises(D.WorkflowError, match="expects LATENT"):
        D.DAG.from_api(bad)
    bad = json.loads(json.dumps(w))
    bad["8"]["class_type"] = "SomeCustomNode"
    with pytest.raises(D.WorkflowError, match="non-allowlisted"):
        D.DAG.from_api(bad)
    bad = json.loads(json.dumps(w))
    bad["5"]["inputs"]["width"] = ["8", 0]
    bad["6"]["inputs"]["text"] = ["9", 0]
    with pytest.raises(D.WorkflowError):
        D.DAG.from_api(bad)
    bad = json.loads(json.dumps(w))
    del bad["3"]["inputs"]["steps"]
    with pytest.raises(D.WorkflowError, match="missing required"):
        D.DAG.from_api(bad)


def test_check_assignment_flags_cut_colocation_edge():
    g = workloads.load("W4")
    assign = {n: "p0" for n in g.compute_nodes()}
    assert g.check_assignment(assign) == []
    assign["21"] = "p1"
    assert any("is cut" in e for e in g.check_assignment(assign))
