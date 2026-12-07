"""Tool groups. Each module exposes `register(mcp, sn, settings)`.

Each tool is tagged read, write or delete and registered only when READ_ENABLE,
WRITE_ENABLE or DELETE_ENABLE allow them (see tool_registrar in _common.py), and
destructive ones also need approval.
Developer tools (dev.py) also need ENABLE_DEV_TOOLS=true.
"""

from . import access, dev, info, operations, properties, tables, update_sets, users

MODULES = (info, users, access, properties, update_sets, operations, tables, dev)

__all__ = ["MODULES"]
