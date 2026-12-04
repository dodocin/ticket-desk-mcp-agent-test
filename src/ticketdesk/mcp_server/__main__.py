"""`make mcp` -> run the Ticket Desk MCP server over stdio."""

from __future__ import annotations

from ticketdesk.mcp_server.server import server


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
