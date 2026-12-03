"""ComfyUI custom nodes for DAPS: DapsSend, DapsRecv, DapsMemCap (runbook item 3.2).

Install by symlinking this folder into ``ComfyUI/custom_nodes/`` and installing ``daps`` and
``trajver`` (``pip install -r daps/requirements-dev.txt``). At load it applies the worker's memory
cap from ``DAPS_MEM_CAP_GB`` (see ``daps.memcap``).
"""
from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS, on_load

on_load()

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
