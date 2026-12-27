---
title: Who can do what
description: Share the administration of a workspace among several people, and decide who can create projects, publish, export, invite guests, connect sources and apps, and create agents.
---

This page is for the owners and admins of a company workspace. Two things are here: **duties**, which give a part of the administration to somebody who is not an admin, and **what each person can do**, seven permissions that you turn on for everybody, for some, or for nobody. Neither opens a project, a page or a level to anybody: what a person reads is decided in [People](people.md).

After an update nothing changes until you choose: nobody has a duty, and each permission is as it was before.

## Duties

Somebody who invites new colleagues does not need to change the models, and who looks after the models does not need to read the audit log. Give them a duty in place of the role that manages everything. An owner does it in **Settings, People and access**: open the line of a person who reads or writes and, under **Duties**, tick one or more.

| Duty | What it lets them do | What it does not |
| --- | --- | --- |
| **People** | Invite, suspend, reactivate, move between **Reads** and **Writes**, set the level of confidential things up to their own, choose who is in the groups. | Touch owners, admins, themselves or anybody with a duty. Change what a group opens, which projects a person has by hand, last days or who is external. Remove somebody from the workspace. |
| **AI and costs** | Choose among the models an admin already approved, test them, see what is spent, set the monthly limit of an agent, turn it off and stop its work. | Enter a key or an address, change what an agent does, turn it on, read questions and answers. |
| **Security and activity** | Read the [audit log](audit.md), require [two-step verification](two-step.md), take [public pages](public-links.md) offline, lower or raise what an external AI can read up to their own level. | Stop requiring two-step verification, publish, change who can do what, see anything they do not already open. |

Some rules hold for all of them:

- Only an owner gives and takes duties. Owners and admins have all of them, so there is nothing to tick for them. Only an owner makes somebody an admin: an admin cannot.
- Only an owner raises their own access. An admin, or whoever has a duty, cannot give themselves a higher role or level, nor move their own last day further.
- Nobody gives more than they have. Somebody who looks after people and writes up to **Internal** cannot invite an admin, raise anybody to **Confidential**, nor reactivate a person who opens a private project closed to them. Where they only read in one project, they cannot give a role that writes there: neither with an invitation to every open project, nor with a group. The invitation is checked again when it is accepted.
- Rows can be kept for the people they are assigned to, and somebody still invited can have some. When rows are assigned to an invitation somebody else made, only an owner or an admin sends it again. An invitation they made stops working once it is assigned rows closed to them, until an owner or an admin sends it again.
- A group that opens a private project, or that allows something they cannot do, takes new people from them only when an owner ticks **Can add somebody to this group**, in the group. They can always take people out. The name of a project they do not open is not shown.
- A duty is used in the browser. Access tokens, connected apps and agents never have one.
- It ends the moment you take it away, or the person is suspended, becomes external or reaches their last day. External people and guests cannot have one.
- In the log they do not see entries about what they do not open: see [what each person sees](audit.md#what-each-admin-sees).

Every change is in the audit log, as `member.change_duties`.

The workspace always has an owner: the last one cannot be demoted, suspended or removed. Two are safer, and Syna says so in the line of the only owner.

Through the API, an owner sends `duties`, a list of `people`, `ai` and `security`, to `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}`.

## What each person can do

Open **Settings, What each person can do**. Each line is a permission, and says who has it now. Everybody can read the page; owners and admins change it.

| Line | Who has it at first | API name |
| --- | --- | --- |
| **Create projects** | Who manages the workspace | `create_projects` |
| **Publish on the web** | Nobody | `public_links` |
| **Export** | Everyone | `export` |
| **Invite guests** | Who manages the workspace | `guests` |
| **Connect their own sources** | Who can write | `personal_sources` |
| **Connect AI apps, such as Claude** | Everyone | `connect_apps` |
| **Create agents** | Who manages the workspace | `create_agents` |

The choices are **Nobody**, **Who manages the workspace**, **Who can write**, **Everyone** and **Only these groups**. A line offers only the ones that make sense: inviting guests has **Whoever manages a channel too** in place of **Who can write**.

- **Nobody** is for everybody, owners included.
- **Only these groups** adds who manages the workspace. When a person is in two groups, one that allows it is enough.
- A permission does not replace the role. It always takes being able to edit a page to publish it, managing a project to export it whole, and writing in the workspace to create a project, a source or an agent.
- External people never create projects or agents.
- Whoever creates a project manages it. Whoever creates an agent gives it their own access, and changes only their own. The agents of people who are not admins have [more limits](agents.md#agents-of-people-who-are-not-admins).

A person who cannot do something sees why, in the place where they would do it: "Only who manages this workspace can export." The rule is applied by the server in every way in: the app, the API, the tools of assistants, agents, automations and work left to finish in the background.

### What is already there

When you take a permission away, Syna first counts what depends on it: the pages, forms and sites on the web (also those nobody can open right now, because they are in the trash or their person is suspended), the connected sources, the agents. Then it asks:

- **Turn off** stops them at once. Allowing it again does not turn them back on: whoever owns them does.
- **Leave it** lets what those people have go on as it is. New things take the permission. The page says how many people this is about.

Two things have no choice. The apps of who can no longer connect them stop reaching this workspace at once; their access is not deleted, and works again if you allow it again. Exports being prepared are not finished, and those ready are not handed over.

The link that shows somebody's tasks in their own calendar follows none of these permissions: it goes on with **Connect AI apps, such as Claude** and **Export** set to **Nobody**. Each person turns off their own.

Projects that were created stay, with the people who manage them.

### Through the API

`GET /api/v1/workspaces/{workspace_id}/rules` says to any member who can do what. An owner or an admin changes it in a browser session with `PATCH /api/v1/workspaces/{workspace_id}/settings`, using the names above with `off`, `admins`, `managers` (only for `guests`), `editors`, `everyone` or `groups`. `allowed_groups` lists the ids of the groups for each name. `?existing=keep` leaves what is there, `?existing=stop` is the default. `POST .../settings/preview` takes the same body and answers what would stop, changing nothing.

What is refused answers 403 `permission.not_allowed_here`, with the name of the permission and who has it. A route that needs a duty answers `permission.duty_required`.
