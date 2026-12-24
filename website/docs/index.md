---
title: Syna documentation
nav: Overview
description: How to try Syna, run it on your own server, set up a workspace, use it every day and build on it.
---

Syna is a self-hosted second brain for a company or for one person. People write pages, databases and whiteboards, talk in channels and direct conversations, connectors import memory from the tools the company already uses, and everyone searches and asks questions over it. Answers cite their sources or say that the workspace does not cover the question. Roles and confidentiality levels decide who sees what, everywhere: in pages, conversations, search, answers, rules and the agent server.

Syna is in early development. This documentation describes what the current code does. Where a feature is planned but not built yet, the pages say so or leave it out.

## Start here

- [Quick start](quick-start.md): run Syna with Docker and explore the sample company in about ten minutes.
- [Roles, levels and projects](concepts/access.md): the access model, in one page.
- [Trust rules](concepts/trust-rules.md): the rules every feature follows, including background jobs and agents.

## By what you are doing

| You want to | Read |
| --- | --- |
| Decide whether Syna fits | [Quick start](quick-start.md), [Trust rules](concepts/trust-rules.md), [What leaves the instance](concepts/what-leaves.md) |
| Install and run a server | [Installation](operate/install.md), [Model providers](operate/model-providers.md), [Security](operate/security.md), [Configuration](reference/configuration.md) |
| Set up a company workspace | [People](admin/people.md), [Projects and levels](admin/projects-and-levels.md), [Connections](admin/connections.md), [Guests](admin/guests.md), [Bots and webhooks](admin/bots-and-webhooks.md) |
| Find your way around | [Sidebar and favourites](use/sidebar.md), [Search](use/search.md), [Notifications](use/notifications.md) |
| Write and talk | [Pages](use/pages.md), [Databases](use/databases.md), [Whiteboards](use/whiteboards.md), [Conversations](use/conversations.md), [Comments](use/comments.md) |
| Find and trust what you know | [Ask Syna](use/ask.md), [Memory](use/memory.md), [Review inbox and knowledge health](use/review-and-health.md), [Knowledge graph](use/graph.md) |
| Bring content in or take it out | [Connectors](connectors/index.md), [Captures](use/captures.md), [Files and imports](use/capture-and-import.md), [Exports](use/exports.md) |
| Connect an agent or a script | [Agent server](develop/agent-server.md), [HTTP API](develop/api.md) |
| Add a new source | [Writing a connector](develop/connectors.md) |

## The parts of Syna

- **Workspaces and projects.** An instance holds workspaces, either a company's or one person's. Each workspace has projects, and every piece of content belongs to exactly one project. See [Workspaces and projects](concepts/workspaces.md).
- **Pages, databases and whiteboards.** Collaborative pages with columns, revisions and a trash; databases with ten kinds of view, from table and board to timeline, chart and map, and calculations; whiteboards nested under pages or shown inside them, with pages as cards. See [Pages](use/pages.md), [Databases](use/databases.md) and [Whiteboards](use/whiteboards.md).
- **Conversations.** Channels for a project, direct and group conversations, threads, mentions, scheduled messages, guests, bots and webhooks, with the assistant answering in a thread when mentioned. See [Conversations](use/conversations.md).
- **Memory.** Everything that can be searched and cited: items imported by connectors, files, notes, facts, and a mirror of every page. See [Memory](concepts/memory.md).
- **Search and Ask Syna.** Full-text search in English and Italian from the moment something is saved, meaning-based search when a model is configured, and answers built only from what the person asking can read. See [Search](use/search.md) and [Ask Syna](use/ask.md).
- **Rules and living blocks.** Summaries, fact extraction, classification and digests that run by themselves, and page sections that keep themselves up to date, within fixed limits and a daily budget of model calls. See [Rules and living blocks](use/rules.md) and [Automation limits](admin/automation-limits.md).
- **The agent server.** A Model Context Protocol server at `/mcp` where external agents work in four areas (knowledge, databases, whiteboards, conversations) as the person whose token they use, under the same access rules. See [Agent server](develop/agent-server.md).
