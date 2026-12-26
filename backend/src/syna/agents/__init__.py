"""Agents: members of a workspace that work by themselves, within what an admin allowed.

Modules
-------
* ``schemas``: what an agent may do and what starts it, and the API models.
* ``service``: creating, changing and stopping agents; who sees them.
* ``credential``: the access one run has, and how it ends.
* ``triggers``: the schedule, the events and the mentions that queue a run.
* ``runner``: one run: its turn with the model, its limits, its record.
* ``writing``: what an agent writes: its sources, where it may go, how it is undone.
* ``verify``: the second pass over the result of a run.
* ``log``: the runs, for those who may read what they read.
* ``templates``: the ready examples.

Trust
-----
* An agent never has an access of its own. Each run gets a credential of the admin behind
  the agent (``Agent.sponsor_id``), narrowed to the projects and the level chosen, and, when
  a person asked for the run, to what that person reaches too. It reaches no private page,
  no direct conversation and only the private channels the agent was added to
  (``syna.permissions.audiences_reached``). The admin must still administer the workspace at
  every run: otherwise the agent pauses.
* Whoever changes an agent becomes the admin behind it, so nobody makes an agent do what
  they cannot do themselves.
* It writes by itself only in the projects chosen for it. Anywhere else a write becomes a
  proposal the admin confirms in Ask. It has no tool that deletes, or that changes people,
  levels, settings, tokens or public links.
* What it reads is data, labelled as such, and what it writes never goes where more people
  read it than its sources (``syna.ask.provenance``).
* What an agent writes starts no rule and no agent.
* The credential is deleted when the run ends or is stopped: a write still in progress is
  refused with it.

``syna.auth.principal`` imports ``models``: this package imports nothing else here, and the
event handlers are registered by ``router`` and ``tasks``.
"""

CAPABILITIES = ("workspace_agents",)
