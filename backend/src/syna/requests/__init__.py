"""Asking to open something one cannot see, and answering it.

Whoever asks is told the same whether the thing exists or not: the route only checks how
often they ask and queues ``requests.ask``, which finds the thing out of their sight.

* ``things``: what can be asked for, as somebody reads it now and whether they may share it.
* ``asking``: from an address to an open request, who is told, and how a request ends.
* ``deciding``: what an answer does, always through the functions that change access.
* ``notices``: the notifications, each read again under the access of its reader.

A request keeps no title and no level: both are read when it is shown. Tokens, agents and bots
neither ask nor decide.
"""
