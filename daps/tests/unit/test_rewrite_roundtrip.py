"""Rewrite with no cuts gives back the identical workflow (runbook 3.1); basic cut wiring."""
import pytest

from daps import rewrite, workloads


@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
def test_no_cut_rewrite_is_identical(wid):
    wf = workloads.instantiate(wid, "a red fox in snow", seed=11, job_id="job-1")
    from daps.dag import DAG
    g = DAG.from_api(wf, wid)
    subs = rewrite.split(g, {n: "p0" for n in g.compute_nodes()}, "job-1")
    assert list(subs) == ["p0"]
    assert subs["p0"].workflow == wf
    assert list(subs["p0"].workflow) == list(wf)          # node order too
    assert not subs["p0"].sends and not subs["p0"].recvs


def test_w1_cut_between_sampler_and_vae():
    from daps.dag import DAG
    wf = workloads.instantiate("W1", "p", 1, "job-2")
    g = DAG.from_api(wf)
    assign = {n: "a" for n in g.compute_nodes()}
    assign["8"] = assign["9"] = "b"
    subs = rewrite.split(g, assign, "job-2")
    a, b = subs["a"].workflow, subs["b"].workflow
    assert "4" in a and "4" in b                           # the checkpoint loader is replicated
    (sid,) = subs["a"].sends.values()
    (rid,) = subs["b"].recvs.values()
    assert a[sid]["class_type"] == "DapsSend" and a[sid]["inputs"]["value"] == ["3", 0]
    assert a[sid]["inputs"]["kind"] == "LATENT" and a[sid]["inputs"]["job_id"] == "job-2"
    assert b["8"]["inputs"]["samples"] == [rid, 0]
    assert b[rid]["inputs"]["handoff_id"] == a[sid]["inputs"]["handoff_id"] == "3.0=>b"
    assert "9" not in a and "3" not in b
    assert subs["b"].upstream == {"a"} and subs["a"].downstream == {"b"}


def test_cutting_a_model_edge_is_refused():
    from daps.dag import DAG
    g = DAG.from_api(workloads.template("W4"))
    assign = {n: "a" for n in g.compute_nodes()}
    assign["21"] = "b"
    with pytest.raises(rewrite.RewriteError, match="is cut"):
        rewrite.split(g, assign, "j")
