---
title: Syna documentation
nav: Overview
description: How to try Syna, run it on your own server, set up a workspace, use it every day and build on it.
---

Syna is a self-hosted second brain for a company or for one person. People write pages and databases, connectors import memory from the tools the company already uses, and everyone searches and asks questions over it. Answers cite their sources or say that the workspace does not cover the question. Roles and confidentiality levels decide who sees what, everywhere: in pages, search, answers, rules and the agent server.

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
| Set up a company workspace | [People and roles](admin/people.md), [Projects and levels](admin/projects-and-levels.md), [Connections](admin/connections.md) |
| Write and find things | [Pages](use/pages.md), [Search](use/search.md), [Ask Syna](use/ask.md), [Memory](use/memory.md) |
| Bring content in | [Connectors](connectors/index.md), [Files and imports](use/capture-and-import.md) |
| Connect an agent or a script | [Agent server](develop/agent-server.md), [HTTP API](develop/api.md) |
| Add a new source | [Writing a connector](develop/connectors.md) |

## The parts of Syna

- **Workspaces and projects.** An instance holds workspaces, either a company's or one person's. Each workspace has projects, and every piece of content belongs to exactly one project. See [Workspaces and projects](concepts/workspaces.md).
- **Pages, databases and whiteboards.** Collaborative documents with revisions and a trash, databases with several kinds of views, and whiteboards. See [Pages](use/pages.md).
- **Memory.** Everything that can be searched and cited: items imported by connectors, files, notes, facts, and a mirror of every page. See [Memory](concepts/memory.md).
- **Search and Ask Syna.** Full-text search in English and Italian from the moment something is saved, meaning-based search when a model is configured, and answers built only from what the person asking can read. See [Search](use/search.md) and [Ask Syna](use/ask.md).
- **Rules and living blocks.** Summaries, fact extraction, classification and digests that run by themselves, and page sections that keep themselves up to date. See [Rules and living blocks](use/rules.md).
- **The agent server.** A Model Context Protocol server at `/mcp` for external agents, under the same access rules. See [Agent server](develop/agent-server.md).
