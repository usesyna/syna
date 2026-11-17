"""Knowledge health: the pages nobody has updated for a long time.

A page is stale when neither an edit nor a review ("still accurate") happened
within the threshold of its workspace (``stale_page_days`` in the workspace
settings, 180 days by default). The list is for the editors of the pages:
it is ranked by how much the page is still relied on (pages linking to it or
citing it, facts derived from it), counted only among what the reader can
read, so nothing hidden adds to a count.

Marking a page as still accurate records who and when (``page_reviews``) and
restarts its clock; readers see it on the page as "reviewed on ... by ...".
"""

CAPABILITIES = ("knowledge_health",)
