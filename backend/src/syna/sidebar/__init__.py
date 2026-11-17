"""The sidebar each person arranges for themselves, in each workspace.

The layout is owned by the web app: the order of the sections and of the
entries inside them, and what the person hid. The server checks it only for
safety (known fields, the shape of keys and ids, sizes) and never interprets
the ids it holds: it stores what the person sent and gives it back to that
person only, so it tells nobody anything about projects or conversations. The
row belongs to the membership and goes with it.
"""
