"""Search over the memory: full text and embeddings, fused, inside the access scope.

Public API (``syna.search.service``)
------------------------------------
For other domains (grounded answers, MCP tools), with the caller's principal:

* ``search(session, principal, query, *, workspace_ids=None, project_ids=None,
  filters=SearchFilters(), limit=20, cursor=None, match="all") -> SearchResults``:
  one hit per item, best first, with a snippet of its best chunk as plain-text
  parts, facets over all the results and ``mode`` (``"hybrid"`` or ``"text"``
  when no embedding model could be used, with ``notice`` saying why). By words,
  a chunk needs every word of the query; ``match="any"`` treats it as a question,
  as ``retrieve`` does.
* ``retrieve(session, principal, query, *, workspace_ids=None, project_ids=None,
  filters=SearchFilters(), k=8, within_ceiling=True, match="any") ->
  list[RetrievedChunk]``: the passages to ground an answer on, each with its
  text, item, title, kind, link, level and score. ``within_ceiling`` keeps only
  what each workspace allows to send to an external model provider. The query
  is a question: by words, a chunk needs any of its meaningful words and is
  ranked by how much of the question it covers.
* ``retrieve_shared(session, principals, query, *, workspace_id,
  audience_id=None, k=8, within_ceiling=True, match="any") -> list[RetrievedChunk]``: the
  passages every one of several readers can read (an answer posted in a
  conversation). Their access scopes are reduced to what they have in common:
  the projects all of them reach at the lowest clearance among them; content
  of a private audience only when it is ``audience_id`` and all are in it.
* ``suggest(session, principal, text, *, workspace_ids=None, project_ids=None,
  kinds=None, limit=8) -> list[Suggestion]``: readable items whose title
  matches what is being typed, every word as a prefix; no model, no snippet.

Both build every query on ``syna.memory.access.readable``: role, project
membership, clearance, token limits, audiences, trash and review status apply
inside the SQL, read from ``memory_items`` at query time.

Indexing (``syna.search.indexing``): text in the transaction of each memory
change, embeddings in the worker, a sweeper for what is missed; operations:
``request_reindex(session, workspace_id=None, embeddings=False)``, the command
``syna search reindex`` and ``POST /workspaces/{id}/search/reindex``.

Storage of vectors
------------------
``memory_chunks.embedding`` is a ``vector`` column without dimensions, next to
``embedding_model`` and ``embedding_dimensions``. One column holds vectors of
any size, so a workspace can switch models (or the instance its dimensions)
while the vectors of the previous model stay in place and the new ones are
written chunk by chunk; queries compare only vectors of the current model and
dimensions, never mixing two. Approximate nearest neighbour search needs a
fixed size, so the HNSW index is a partial expression index for the default
(``(embedding::vector(1536)) vector_cosine_ops WHERE embedding_dimensions =
1536``), and queries use the same cast with literal dimensions so the planner
can pick it. Vectors of other sizes are searched exactly, which stays fast for
the chunks of a few workspaces; an operator who runs another size can add the
matching partial index (HNSW takes up to 2000 dimensions). A column per size or
a table per model would need a schema change for every new model.
"""

from syna import events
from syna.search import indexing

CAPABILITIES = ("search",)

events.subscribe(indexing.on_memory_event, actions=indexing.MEMORY_ACTIONS)
events.subscribe(indexing.on_workspace_event, actions=indexing.WORKSPACE_ACTIONS)
