"""The draft models.json (for Anjas's approval): covers every model the workflows use; nothing hashed yet."""
import json

from daps import paths, workloads


def test_models_draft_covers_workflows_and_is_unhashed():
    d = json.loads((paths.CONFIGS / "models.json").read_text())
    esj = {m["filename"] for m in json.loads((paths.ARTIFACT / "experiments" / "configs" / "models.json").read_text())["models"]}
    mine = {m["filename"]: m for m in d["models"]}
    for wid in workloads.WORKFLOW_IDS:
        for n in workloads.load(wid).nodes.values():
            for _, f in n.model_files:
                assert f in mine or f in esj, (wid, f)
    for m in d["models"]:
        assert m["sha256"] == ""                     # nothing downloaded
        assert isinstance(m["licence_verified"], bool) and m["licence"] and m["licence_checked_at"]
        assert m["repo"] and m["dir"]
