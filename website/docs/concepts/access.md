---
title: Roles, levels and projects
nav: Roles and levels
description: Who can read and change what. One rule, computed on every request, applied the same way in pages, search, answers, rules and the agent server.
---

Access in Syna rests on three things: the role a person has, the projects they can reach, and their clearance against the confidentiality level of each item.

## Roles

Every member of a company workspace has one role. Settings calls them **Owns it**, **Manages**, **Writes** and **Reads**.

| Role | What it allows |
| --- | --- |
| `owner` | Everything an admin can do, with unlimited clearance. Only an owner can make someone an owner or an admin. |
| `admin` | Manage settings, members, levels, connections and all projects. |
| `editor` | Create and edit content, and add personal connections. |
| `viewer` | Read, search, ask, comment, and use the agent server in read mode. |

A role can carry one or more [duties](../admin/who-can-do-what.md#duties), which let a person look after the people, the AI or the security without being an admin. What people may do beyond reading and writing, such as publishing or connecting an app, is [chosen for the workspace](../admin/who-can-do-what.md#what-each-person-can-do). Neither opens content.

A **guest** is someone from outside the company invited into named channels. A guest reads and writes only in the conversations they were added to, opens direct conversations only with people they already share a conversation with, and reaches no project, memory, search or member list. Of the pages and databases, they open only the ones [shared with them](../admin/guests.md#share-a-page-with-a-guest). See [Guests](../admin/guests.md).

A project member can carry a role of their own for that project (`admin`, `editor` or `viewer`), which replaces their workspace role inside the project. In the sample company, Tomás Ferreira is a viewer of the workspace and an editor in the Customer support project.

## Projects

A project with `workspace` visibility is open to every member of the workspace. A `private` project is open only to its members and to the workspace's owners and admins. People outside a private project do not see that it exists.

An admin can also [limit a person to some projects](../admin/people.md#let-someone-see-only-some-projects). They reach only the projects they were added to, whatever the visibility of the others, and a project created later stays closed to them until someone adds them. Owners and admins cannot be limited. While a limited person does not reach an open project, Syna treats what comes from it as it treats a private project: the assistant and the rules do not carry its content where that person could read it. This holds also when it is the person who changes: when someone limited to some projects starts reading a place, what Syna wrote there from a project they do not reach is taken out in the same moment, or, for a whole page, kept for the readers who reach both. What people copied by hand stays where it is.

## Levels and clearance

Each workspace keeps an ordered list of confidentiality levels. A level is identified by an integer rank; the higher the rank, the fewer people can read it. New workspaces start with four:

| Level | Rank |
| --- | --- |
| Public | 0 |
| Internal | 10 |
| Restricted | 20 |
| Confidential | 30 |

Names and colours can be changed and levels can be added. A rank never changes once the level exists.

Every member has a clearance, which is a rank. Owners have unlimited clearance. Every page, database row, whiteboard and memory item has a level.

## The rule

A person can see an item when both are true:

1. the item's project is open to them, and
2. the item's level rank is at or below their clearance.

Two limits keep the model safe to delegate:

- Nobody can give content a level above their own clearance.
- Nobody grants a clearance, a duty or a permission they do not have.

The rule is computed on every request, in one place in the code. Pages, search, Ask Syna, backlinks, citations, rules and the agent server all use the same functions, so a change of role, clearance or membership takes effect at once everywhere.

## Private audiences

Some content is limited to a named set of people on top of project and level: private channels, direct conversations and group conversations. Only the people in them read them, and the same holds for everything derived from them, in search, Ask Syna and the agent server. Workspace owners and admins get no access to a conversation they are not part of. Direct conversations belong to no project and have no level. See [Conversations](../use/conversations.md).

## Single pages and databases

A page or a database can be given to a [guest](../admin/guests.md#share-a-page-with-a-guest), and a database also to a [member who does not have its project](../use/databases.md#share-a-database-with-someone-outside-the-project). It opens that one thing to read, or to read and comment, in a screen of its own. The level still has to be at or below their clearance, and nothing else of the project opens with it.

## Personal access tokens

Scripts and agents act through personal access tokens. A token always acts as its owner, with the owner's role and clearance, and can only narrow them:

- to one workspace, or all the owner's workspaces;
- to some projects;
- to a maximum level;
- to read-only.

A token never reads more than its owner could. It receives conversation text only when it was created with the conversations option: then it reads the conversations its owner reads; without it, it never receives conversation text, not even what public channels contribute to the memory. A token limited to some projects or capped at a level never reaches direct conversations, with or without that option. Suspending or removing a member revokes their tokens for that workspace. See [Agent server](../develop/agent-server.md).

## What people without access see

Something you cannot open is not shown with a title, a snippet or a count. Inside a page, a citation or a link to it is left out of the text; elsewhere, such as in a comment or a message, it appears as a restricted placeholder. A list of results does not say how many items were left out. A link to something that does not exist, or that belongs to another workspace, looks exactly the same, and whoever meets it can [ask for access](../admin/people.md#requests-for-access). The [trust rules](trust-rules.md) list every place this applies.
