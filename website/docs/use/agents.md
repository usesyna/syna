---
title: Agents
description: Members of a workspace that work by themselves. How to ask one for something, how to read what it did, and how to undo it.
---

An agent is a member of a workspace that is not a person. It has a name, a picture and written instructions, and it works by itself: it can prepare a summary every Friday, remind a channel of late tasks, or answer when someone mentions it. An admin, or somebody the workspace lets, sets it up and decides what it may read and where it may write: see [Set up agents](../admin/agents.md).

Wherever an agent appears it carries the mark **Agent**: in chat, in comments, in notifications and in the versions of a page.

## Ask an agent for something

Type `@` and the name of the agent in a channel it was added to, or in a comment on a page of its projects, and write what you need. The menu of `@` lists the agents that answer in that channel. It replies in the same thread.

An agent that you ask uses only what you can read too. It never tells you something you could not open yourself, and it answers no more than six times in ten minutes to the same person.

Not every agent answers: who set it up decides it for each one.

## What it writes

- **Every fact has its source.** What an agent writes carries numbered links to the pages and items it comes from. Open one to check.
- **A second pass checks the result.** Before a run ends, its text is compared with the instructions and the sources. What could not be confirmed is listed under **Not verified**. The check is made by a language model too: it helps you decide where to look, it does not replace looking.
- **It shows nothing from outside.** An agent cannot add images or embeds from the web, and links only to addresses it found in what it read.
- **It asks where it was not allowed.** Outside the projects where it may write, on pages that are public on the web or given to single people, and where a change would reach a row of another project, an agent only proposes: the person it works for finds the proposal in Ask, with the same preview as any other, for seven days.

An agent never deletes for good, never changes people, access, levels, settings, tokens or public links, and never sends mail.

## Read what it did

Open **Settings**, your workspace, then **Agents**, and choose one. **What it did** lists its runs, newest first. Each tells why it started, what it read, what it changed, what it cost, with which model, how it ended and what could not be verified.

You see a run only as far as you can read what it read. When a run read something you cannot open, or something that no longer exists, the line says which of the two and nothing else.

## Undo a change

Open the run and choose **Undo** next to the change. The page or the row goes back to what it was, and a page or a message the agent made is removed. If anyone changed the page or the row afterwards, Syna refuses to undo it and leaves their work alone: use the versions of the page instead.

You can undo what you could change yourself. A message or a reply can be taken back only by an admin.

## When a source goes away

What an agent adds to a page or a row you made must not outlive the readers of its source. When the source is moved to the trash, moved to other readers, or raised to a higher level, the blocks, the values and the comments that came from it are removed, from the versions of the page too. Your page or row stays. A page the agent made from that source closes as a whole.

The same holds for what you confirm in Ask and for what your own assistant writes.
