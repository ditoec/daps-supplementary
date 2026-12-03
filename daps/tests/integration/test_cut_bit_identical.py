"""GPU acceptance of runbook 3.1 and 3.2 (skipped without CUDA and without two live workers).

* 3.1: parse -> rewrite with no cuts -> ComfyUI gives a bit-identical image.
* 3.2: W1 cut between sampler and VAE on two workers of the same device type gives a
  bit-identical image.

Setup (integration tests use SD1.5 on one GPU, as in ESJ): two ComfyUI workers at the pinned
commit with ``comfyui_daps`` and ``KSamplerTrajectory`` installed and the SD1.5 checkpoint, plus
the hand-off server of worker B. Their URLs come from the environment, never from a file:

    DAPS_COMFY_A=http://<internal-ip>:<port>  DAPS_COMFY_B=...  DAPS_HANDOFF_B=<internal-ip>:<port>
    pytest daps/tests/integration -m integration
"""
import hashlib
import os

import pytest

from tests.conftest import requires_cuda

pytestmark = [pytest.mark.integration, requires_cuda]

A, B, HB = (os.environ.get(k) for k in ("DAPS_COMFY_A", "DAPS_COMFY_B", "DAPS_HANDOFF_B"))
need_workers = pytest.mark.skipif(not (A and B and HB), reason="needs DAPS_COMFY_A, DAPS_COMFY_B, DAPS_HANDOFF_B")
SD15 = "v1-5-pruned-emaonly.safetensors"


def w1_sd15(job_id):
    from daps import workloads
    wf = workloads.instantiate("W1", "a lighthouse on a cliff at sunset, oil painting", 0, job_id)
    wf["4"]["inputs"]["ckpt_name"] = SD15
    wf["5"]["inputs"].update(width=512, height=512)
    return wf


def run_image(client, wf):
    from daps.comfyclient import ComfyClient
    h = client.wait(client.submit(wf), timeout_s=1800)
    assert ComfyClient.ok(h), h.get("status")
    (img,) = ComfyClient.output_images(h)
    return hashlib.sha256(client.view(img["filename"], img.get("subfolder", ""), img.get("type", "output"))).hexdigest()


@need_workers
def test_no_cut_rewrite_gives_identical_image():
    from daps import rewrite
    from daps.comfyclient import ComfyClient
    from daps.dag import DAG
    c = ComfyClient(A)
    wf = w1_sd15("it-nocut")
    g = DAG.from_api(wf)
    sub = rewrite.split(g, {n: "a" for n in g.compute_nodes()}, "it-nocut")["a"].workflow
    assert run_image(c, wf) == run_image(c, sub)


@need_workers
def test_w1_cut_sampler_vae_two_workers_identical_image():
    from daps import rewrite
    from daps.comfyclient import ComfyClient
    from daps.dag import DAG
    a, b = ComfyClient(A), ComfyClient(B)
    whole = run_image(a, w1_sd15("it-whole"))
    wf = w1_sd15("it-cut")
    g = DAG.from_api(wf)
    assign = {n: "a" for n in g.compute_nodes()}
    assign["8"] = assign["9"] = "b"
    subs = rewrite.split(g, assign, "it-cut", endpoints={"b": HB})
    ha = a.wait(a.submit(subs["a"].workflow), timeout_s=1800)
    assert ComfyClient.ok(ha)
    assert run_image(b, subs["b"].workflow) == whole
