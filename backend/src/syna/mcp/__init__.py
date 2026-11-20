"""The MCP server: external agents search and read the knowledge and write notes and pages.

* ``syna.mcp.server``: the Streamable HTTP endpoint mounted at ``/mcp`` by
  ``syna.main`` (authentication with personal access tokens, rate limit, the
  ``mcp_enabled`` instance setting) and the handlers of the SDK's low-level
  server.
* ``syna.mcp.tools``: the tools, registered with ``@tool``. They call the
  services of the other domains with the token's principal and contain no
  access rule of their own. Writes are audited as ``mcp.write``, or
  ``assistant.write`` when the assistant calls them (``Call.actor``).
* ``syna.mcp.invoke``: one tool call, apart from the transport, for the MCP
  server and the assistant alike.
* ``syna.mcp.content``: ``syna://`` addresses, the untrusted-content label and
  the Markdown of pages with their citations.
* ``syna.mcp.router``: ``GET /api/v1/mcp/client-config``, what the "Connect an
  agent" screen shows.
"""

CAPABILITIES = ("mcp",)
