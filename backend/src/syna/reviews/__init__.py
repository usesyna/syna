"""The periodic check of who has access.

An owner turns it on, every three, six or twelve months, or starts one. A review writes down who
is in each group, who was added to each private project, and who administers the workspace. The
people responsible for a group answer for its people, those given the administration of a project
for its own, the owners for the rest and in the place of who is not there or did not answer after
two reminders. Nobody answers for themselves.

* ``lists``: what a review writes down, who may answer for whom, and what still counts.
* ``answers``: keeping or removing somebody, through the functions that change access.
* ``running``: when a review starts, reminds, passes to the owners and ends.
* ``notices``: the notifications, each read again under the access of its reader.
* ``record``: the outcome as a file.

Silence removes nobody: who was not answered for keeps what they have, and the record says so.
"""
