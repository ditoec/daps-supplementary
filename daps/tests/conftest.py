import sys
from pathlib import Path

import pytest

DAPS = Path(__file__).resolve().parents[1]
ARTIFACT_CODE = DAPS.parent / "artifact" / "code"
# Work without an install too: trajver + orchestrator from the pinned submodule, daps from here.
for p in (DAPS, ARTIFACT_CODE):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def cuda_available() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


requires_cuda = pytest.mark.skipif(not cuda_available(), reason="needs CUDA (GPU acceptance test)")


def load_tool(name: str):
    """Import daps/tools/<name>.py as a module (tools/ is a folder of scripts, not a package)."""
    import importlib.util

    path = DAPS / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"daps_tool_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod
