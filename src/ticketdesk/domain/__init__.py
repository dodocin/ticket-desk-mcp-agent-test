"""Pure-Python business logic: models, rules, inventory ops, approval-token checks.

The single source of truth for all behavior. The FastAPI service and the MCP server are thin
adapters over this package — no logic is duplicated between them.
"""
