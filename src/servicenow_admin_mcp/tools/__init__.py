"""Tool groups. Each module exposes `register(mcp, sn, settings)`.

Read tools are always registered. Write tools are registered only when
READ_ONLY is false, and destructive ones also need `confirm=True`.
"""

from . import access, info, operations, properties, tables, update_sets, users

MODULES = (info, users, access, properties, update_sets, operations, tables)

__all__ = ["MODULES"]
