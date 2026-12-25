---
title: Projects and levels
description: Create projects, make one private, give a project its own members and roles, manage confidentiality levels, and choose how extracted facts are reviewed.
---

A workspace holds projects, and every page, memory item and imported record belongs to exactly one project. A person reads something when they reach its project and its confidentiality level is within their clearance. A few things are narrowed further, such as private pages and the rows of a database that [shows each person only their rows](../use/databases.md#show-each-person-only-their-rows). This page covers the two things you set to shape that: the projects people reach, and the levels they are cleared for. The concepts are in [roles, levels and projects](../concepts/access.md); the people side is in [people](people.md).

## Projects

Every workspace starts with a project named General, visible to the whole workspace, with a default level of Internal (rank 10).

### Create a project

Owners and admins open **Projects**, **All projects** in the sidebar (or the **+** beside **Projects**) and choose **New project**: a name, **Who can see it** (everyone in the workspace, or only people you add), the **Default confidentiality level**, and what happens to **Facts Syna extracts from your sources** (use them right away, or review them first). Through the API, `POST /api/v1/workspaces/{workspace_id}/projects` takes:

| Field | Meaning |
| --- | --- |
| `name` | 1 to 120 characters. |
| `slug` | Optional. Lowercase letters, digits and single hyphens, up to 63 characters. Derived from the name when omitted. Unique in the workspace. |
| `visibility` | `workspace` (the default) or `private`. |
| `default_level_rank` | Required. The rank of an existing level, within your own clearance. |
| `fact_review_mode` | `auto` (the default) or `queue`. See [review of extracted facts](#review-of-extracted-facts). |

`GET /api/v1/workspaces/{workspace_id}/projects` lists the projects the caller can reach. `GET /api/v1/projects/{project_id}` reads one.

The default level is what new content in the project gets when the author does not pick one, and the level a connection takes when you do not choose. A person whose clearance is below the default level must choose a level within their clearance.

### Project settings

**Project settings** is a page of [Settings](../use/sidebar.md#settings). Open it from the **Settings** tab of the project, from its **…** menu, or with ⌘, (Ctrl+,) while you are in the project. The people who manage the project change it: its admins, and the workspace's owners and admins. Each line saves on its own.

At the top are **Name**, **Icon**, **Who can open it**, **People of the project** and **New things start as** (the default level). The rest is under **Advanced**, in four groups:

- **What Syna does here**: **What Syna learns by itself** (the [review of extracted facts](#review-of-extracted-facts)), **Instructions for assistants**, and **Gathers what has no project**, which makes it the default project.
- **Pages to check again**: how often a checked page has to be checked again, and whether an edit by someone else reopens it.
- **How pages open**: their width, the lists at the bottom, and [where the fields of a row go](../use/databases.md#where-the-properties-show).
- **Copy or close the project**: **Save as template**, **Export** (see [Exports](../use/exports.md)), **Move**, **Archive** and **Delete**.

### Archive or delete a project

Both are in the **…** menu beside the project's name, and under **Advanced** in **Project settings**.

- **Archive project**, for the admins of the project, puts it away: it leaves the sidebar and the lists, and is found under **Archived** in **All projects** and in search. Everything in it stays readable and works as before. **Take out of the archive** brings it back. The default project cannot be archived, since what has no project lands there: turn on **Gathers what has no project** in another project first. Through the API: `PATCH /api/v1/projects/{project_id}` with `archived`.
- **Delete project…**, for the owners of the workspace, moves it to the trash with everything in it. It can be restored for 30 days from **Settings, Sharing and data**, **Trash**, then it is gone for good.

### Project templates

To start new projects from one you have, open its **Project settings** and choose **Save as template** under **Advanced**. The template keeps the page tree, and the databases with their properties and views. Turn on **Include content** to keep also the text, the rows and their files; a private project is always saved as structure only. **Include automations** and **Include the skills** carry those too: new projects get the rules paused and the skills as drafts. Row templates of databases and buttons in pages come with what the template keeps.

The saved ones are in **Settings, General**, **Project templates** under **Advanced**, where you rename, update, delete them or offer them to all workspaces. People pick a saved template when they create a project, and receive only what their clearance lets them read.

### Visibility

- `workspace`: every active member of the workspace reaches the project with their workspace role, except the people [limited to some projects](people.md#let-someone-see-only-some-projects) who were not added to it.
- `private`: only owners and admins, and the people you add to the project as members.

Owners and admins always reach every project. Making a project private does not remove them.

### Make a project private

In **Project settings**, open **Who can open it** and choose **Only who you add**: Syna names the people who lose access at once and asks you to confirm with **Make it private**. Add the people who should keep access first (see below). Through the API, change `visibility` with `PATCH /api/v1/projects/{project_id}`; narrowing takes effect at once.

### Make a private project visible to the workspace

This widens the audience, so Syna asks you to look first. In **Who can open it**, choose **Everyone in the workspace**: Syna says who else will be able to open the project and read it up to their clearance, and you confirm with **Open to everyone**. People limited to some projects do not get in this way: the line names them, and you add them one by one. Through the API:

1. Send `visibility: workspace` with `dry_run: true`. Nothing changes. The answer lists who would gain access, counted by role and clearance, without names.
2. Send the change again with `confirm_widening: true`. Without it, Syna answers 409 `project.widening_confirmation_required` and includes the same preview.

Widening needs a browser session, not an access token. Even when nobody gains access today, whoever joins the workspace later will, unless they are limited to some projects, which is why the confirmation is always required. The change is recorded in the audit log as `project.change_visibility`, with how many people gained access.

### Project members and project roles

A project can have explicit members, listed in **Project settings**, **People of the project**. **Add someone** adds a person, and the choice beside their name says what they do here: **As in the workspace**, **Reads**, **Writes** or **Manages**. **Remove** takes them off the list.

They matter most in a private project, where they are the only way in besides owners and admins. In an open project they give someone a different role, and they are the way in for a person limited to some projects: adding them here adds the project to the ones they see, and removing them closes it to them again.

- Add a workspace member with `POST /api/v1/projects/{project_id}/members`, with `user_id` and an optional `role`. The person must already be a member of the workspace.
- A `role` of `admin`, `editor` or `viewer` replaces the person's workspace role inside this project. Someone who is a viewer in the workspace can be an editor in one project, and an editor can be limited to viewer in another. A `role` of null keeps the workspace role.
- Change the role with `PATCH /api/v1/projects/{project_id}/members/{user_id}` and remove the person with `DELETE` on the same address.
- List the explicit members with `GET /api/v1/projects/{project_id}/members`. Owners and admins always have access and are not listed unless you add them.

A project role does not change clearance. It does not change anything for owners and admins either, who keep their workspace role in every project. A project admin can change the project and its members. Making someone a project admin needs a browser session.

Adding, changing and removing project members are audited as `project_member.add`, `project_member.change_role` and `project_member.remove`.

## Levels

Each workspace has an ordered list of confidentiality levels. A level has a name, a colour and a rank. Content has a level, and a person has a clearance that is the rank of a level. Content is visible only when its rank is at or below the person's clearance.

The defaults are:

| Name | Rank |
| --- | --- |
| Public | 0 |
| Internal | 10 |
| Restricted | 20 |
| Confidential | 30 |

Owners have unlimited clearance, whatever the levels are.

### Add, rename and recolour levels

In **Settings, People and access**, open **Confidentiality levels** under **Advanced**. Owners and admins see the levels from the most open to the most restricted with how many people read each, **Edit** the name and colour of one, or **Add a level** and choose where it goes. Through the API:

- List the levels with `GET /api/v1/workspaces/{workspace_id}/levels`. Any member can read the list.
- Add one with `POST /api/v1/workspaces/{workspace_id}/levels`, with a `name` of 1 to 60 characters, a `rank` of 0 or more, and a `color` in the form `#RRGGBB`. The name and the rank must be new in the workspace.
- Rename or recolour one with `PATCH /api/v1/workspaces/{workspace_id}/levels/{level_id}`.

The rank of a level never changes once it exists, and there is no route to delete a level. Through the API, plan the gaps: the defaults step by ten, so you can add a level between Internal and Restricted at rank 15 without touching anything. Adding and changing levels is audited as `level.create` and `level.update`.

### Rules for assigning levels

- Nobody assigns a level above their own clearance. This holds for a person writing content, for a project's default level, for a connection, and for the clearance an admin gives to someone else.
- A level that has no matching rank is refused with `level.not_found`.
- Lowering the level of content shows an audience preview first and is audited. Syna never lowers a level on its own, and derived content such as a fact or a summary takes the highest level among its inputs. See [trust rules](../concepts/trust-rules.md).

## Review of extracted facts

Facts that Syna extracts automatically, or that an agent adds, are created according to the project's `fact_review_mode`:

- `auto`: the fact is approved at once and shown as auto-extracted until someone verifies it.
- `queue`: the fact waits as pending until an editor of the project approves or rejects it.

Only approved facts are used by search, answers and agents. A fact a person writes by hand is approved immediately in both modes.

Set the mode when you create the project, or change it later in **Project settings**, **What Syna learns by itself** under **Advanced**: **It uses it right away** is `auto`, **Someone checks it first** is `queue`. Through the API, use `PATCH /api/v1/projects/{project_id}` and a new `fact_review_mode`. The change is audited as `project.change_fact_review_mode`. The mode is read when a fact is created, so it does not change facts that already exist.

Pick `queue` for projects where a wrong fact would do harm, such as legal, finance or customer commitments, and where someone will actually work the inbox. Editors see the waiting facts, with an excerpt of their evidence, at `GET /api/v1/memory/review`, and decide with `POST /api/v1/memory/items/{item_id}/review`. See [memory](../use/memory.md).
