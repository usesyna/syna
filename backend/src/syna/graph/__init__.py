"""The knowledge graph: how pages, memory items, connections and people are linked.

A query layer over existing tables, nothing stored. Nodes are ``page``,
``item`` (a source or a fact; the mirror of a page is the page), ``project``,
``connection`` and ``person`` (a member of the workspace). Edges are
``cites`` (page to item), ``links`` (page to page), ``evidence`` (fact to the
item or page it comes from), ``parent`` (item to its parent item),
``imported_by`` (item to its connection) and ``authored_by`` (page or item to
a member).

Everything goes through the reader's access: a node the reader cannot read is
absent and uncounted, and so is every edge that touches it. People appear only
as members of the workspace being looked at; connections only when the reader
may see them in the connections screen.
"""

CAPABILITIES = ("knowledge_graph",)
