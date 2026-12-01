"""Meeting prep: what the memory knows before a meeting imported from a calendar.

A calendar connector (Google Calendar first) imports each meeting as an ``event`` item
with its attendees in the metadata. The prep page of a meeting is the page of that item:
``GET /memory/items/{id}/prep`` gathers, for the person asking, the facts about each
attendee and about the topic, related items and pages, the previous meetings with the same
people and their action items still open. Nothing is stored: it is computed when it is
read, through the search and the access of that person, so it never shows what they
cannot open, and each entry names the item it comes from. The prep uses the text of the
event (its title, the names of its attendees) only to look things up, as words of a
search: it sends nothing to a model and never reads it as instructions.

Before each meeting with other people (``prep_minutes`` of the connection, 30 by default,
0 for none), the owner of a personal calendar connection is notified that its prep is
ready (``meeting_prep``, once per meeting and start time: a meeting moved is announced
again), when they can still read the event.
"""
