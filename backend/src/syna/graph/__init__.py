"""The knowledge graph: how pages, memory items, connections and people are linked.

A query layer over existing tables, nothing stored. Nodes are ``page``
(docs, databases and their rows), ``whiteboard``, ``item`` (a source or a fact;
the mirror of a page or a whiteboard is that page or whiteboard), ``project``,
``connection`` and ``person`` (a member of the workspace). Edges are ``cites``
(page to item), ``links`` (page to page or whiteboard), ``evidence`` (fact to
the item, page or whiteboard it comes from), ``parent`` (item to its parent
item, row to its database, whiteboard to the page it is kept under),
``imported_by`` (item to its connection) and
``authored_by`` (page, item or whiteboard to a member). Relations between rows
and comments are not part of the graph.

Everything goes through the reader's access: a node the reader cannot read is
absent and uncounted, and so is every edge that touches it; even the cap on the
edges read for one node counts visible edges only. People appear only
as members of the workspace being looked at; connections only when the reader
may see them in the connections screen.
"""

CAPABILITIES = ("knowledge_graph",)
