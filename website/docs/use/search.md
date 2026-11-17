---
title: Search
description: Find pages, imported items, files and facts across a project, a workspace or every workspace you belong to.
---

Search looks through everything in the memory that you can read: pages and database rows, whiteboards, messages of conversations that keep them as knowledge, items imported by connections, uploaded files, notes and approved facts. It returns one result per item, best match first, with the passage that matched.

## Open search

Select **Search or jump to** at the top of the sidebar, or press ⌘K (Ctrl+K). As you type, the palette suggests pages and memories by title, and the places and actions of the app by name. Choose **Search everywhere for** your words to open the full search page, with its filters and **Ask Syna about** your words at the top. The results say "Results depend on what you can access", and when no embedding model is set up, that they match words only.

To search the messages of conversations only, use the search of a conversation: see [Conversations](conversations.md#find-a-message).

## What you can find

Results only ever include what you can read at the moment you search: your role and clearance in each project, the trash and the review status of facts are applied to every query. Totals and facets count only those results, so nothing in the numbers hints at content you cannot read. See [Access](../concepts/access.md).

A page you cannot open does not appear, and neither does its title.

## Choose where to search

At the top of the results, choose **This workspace** or **All my workspaces**; the **Project** filter narrows to one or more projects. Search covers one of three scopes:

- one project;
- one workspace;
- every workspace you belong to. Results say which workspace and project each one comes from.

## Write a query

Type words as you would in a web search engine:

| You type | Syna finds |
| --- | --- |
| `renewal harbourline` | Items with both words. |
| `"release train"` | The exact phrase. |
| `dispatch -mobile` | Items with "dispatch" and without "mobile". |
| `invoice or receipt` | Items with either word. |

Queries have up to 500 characters. Accents and case do not matter, and English and Italian words also match their other forms: "deploy" finds "deployment", "contratto" finds "contratti". A workspace that mixes both languages needs no setting.

## Filter results

Narrow a search with the filters above the results (**Kind**, **Source**, **Project**, **Date**, **Verified**), or through the API:

- **Project**: one or more projects.
- **Kind**: `source`, `fact` or `page`.
- **Source type**: where items come from, such as `github`, `jira`, `upload`, `manual` or `page`.
- **Connection**: items imported by one connection.
- **Author**: the author's name in the source, in any case, or a member of the workspace.
- **Since** and **until**: when it happened.
- **Verified**: only facts a person has verified.

Each search also returns facets: how many results there are per kind, source type, project and workspace, over all the results and not only the first page.

## Words and meaning

When the workspace has an embedding model, search is hybrid: it matches words and meaning, so a search for "customer churn" also finds an item about clients who cancelled. The model is the instance's default or one the workspace sets for itself. See [Models and usage](../admin/models-and-usage.md).

Without a model, or when the provider fails, search still works and matches words only. The results then carry a notice:

| Notice | Meaning |
| --- | --- |
| `no_model` | The workspace has no embedding model. |
| `provider_error` | The model provider could not be reached for this search. |

Items above the workspace's external processing ceiling are never sent to a provider, so they are found by their words only, even in hybrid search. See [What leaves Syna](../concepts/what-leaves.md).

New and changed content is searchable by its words as soon as it is saved. Its meaning is added in the background shortly after.

## Find a title while typing

Syna can also suggest items while you type, matching each word you type against the beginning of the words of their titles. Suggestions are fast, use no model and follow the same access rules.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /search?q=...` | Search every workspace of the caller, or the ones given in `workspace_id`. |
| `GET /workspaces/{workspace_id}/search?q=...` | Search one workspace; add `project_id` for one project. |
| `GET /search/suggest?q=...` | Titles that match what is being typed. |

Results have `mode` (`hybrid` or `text`) and, when words only were used, `notice`. Pass `next_cursor` back as `cursor` for the next page.
