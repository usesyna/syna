---
title: People
description: Invite people, choose their role and clearance, see who can reach what, and suspend or remove someone.
---

This page is for the owners and admins of a company workspace. It covers how people join, how you decide what they can do and read, how you check who has access to what, and how you take access away. For the ideas behind roles and levels, read [roles, levels and projects](../concepts/access.md).

Everything here is in **Settings** (account menu at the bottom of the sidebar), tab **People**, and tab **Access** for the overview. Every member can see who is in the workspace: members who are not admins open **People** from the account menu, as a plain list where they change nothing. People from outside the company who only take part in some channels are [guests](guests.md).

## Roles

Every member of a workspace has one role.

| Role | What the person can do |
| --- | --- |
| `owner` | Everything an admin can do, with unlimited clearance. Only an owner can grant the owner role or change an owner. |
| `admin` | Manage settings, members, levels, projects, connections, models, public links and read the audit log. Reaches every project, private ones included. |
| `editor` | Create and edit content. Can add personal connections. |
| `viewer` | Read, search, ask and use agents in read mode. |

Alongside the role, every member has a clearance: the highest confidentiality level they can read. A person reads something only when they can reach its project and its level is within their clearance. Owners have unlimited clearance. See [projects and levels](projects-and-levels.md) for how levels work.

A personal workspace has one member and takes no invitations.

## Invite people

1. Open **Settings**, **People**, and choose **Invite people**.
2. Enter one or more e-mail addresses, and choose **What they can do**: **Read**, **Write** or **Manage**.
3. Under **What they can see**, tick the private projects they join. Projects open to everyone are already ticked: every member sees them, and who manages opens them all.
4. Read the summary at the bottom: it says which projects they will open, and what stays hidden. Their **Clearance**, the highest confidentiality level they read, is under **Advanced**.
5. Choose **Create invitation**. Each person gets a link that works once, shown to you once.
6. Send each link to its person. When the server sends e-mail, Syna e-mails it too; otherwise the dialog says "Syna doesn't send email on this server yet": share the link yourself.

The person opens the link and creates an account with a name and a password, or signs in and joins if they already have one.

Through the API, create an invitation with `POST /api/v1/workspaces/{workspace_id}/invites`. The fields are:

| Field | Meaning |
| --- | --- |
| `email` | The address of the person. The account that accepts must use this address. |
| `role` | `owner`, `admin`, `editor` or `viewer`. |
| `clearance_rank` | The rank of an existing level. The person reads up to it. |
| `projects` | Optional list of `{project_id, role}`. The person joins these projects when accepting. A `role` of `admin`, `editor` or `viewer` replaces their workspace role inside that project. Leave it empty to keep the workspace role there. |
| `all_projects` | `true` by default. `false` limits the person to `projects`: they do not reach the other projects open to the workspace, nor those created later. At least one project is needed then. |

To invite several people with the same role, clearance and projects, use `POST /api/v1/workspaces/{workspace_id}/invites/bulk` with a list of 1 to 100 emails. Addresses that already belong to a member are skipped and listed in the answer.

### Send the link

The answer to a creation carries `link`, in the form `<SYNA_PUBLIC_BASE_URL>/invite/<token>`. Syna shows it once and keeps only a hash of the token. Copy it and send it to the person through any channel you trust. If you lose it, generate a new one (see below).

The link is valid for `SYNA_INVITE_LIFETIME_DAYS` days, 7 by default. The person opens it, and either creates an account with a name and a password or, if they already have an account with that email, signs in and joins. A person whose address matches an existing account must sign in first, because Syna will not create a second account for the same address. Someone who signs in with a different address cannot use the invitation.

### Manage pending invitations

Pending invitations are listed on **People** under the members, with **New link** (the previous link stops working at once and the expiry starts again) and withdraw. Through the API:

- List them with `GET /api/v1/workspaces/{workspace_id}/invites`. Each shows the email, role, clearance, projects, who invited, and when it expires.
- Revoke one with `DELETE /api/v1/workspaces/{workspace_id}/invites/{invite_id}`.
- Replace a lost link with `POST /api/v1/workspaces/{workspace_id}/invites/{invite_id}/regenerate`. The previous link stops working, the new one is shown once, and the expiry restarts.
- A new invitation to an address that already has a pending one replaces it.

### What needs a browser session

Anything that grants privileges needs a signed-in browser session. An access token is refused with `auth.session_required`. This covers inviting an owner or admin, and inviting anyone with a clearance above the lowest level (rank 0). Inviting a viewer or editor at rank 0 works with a token.

## Choose a role and a clearance

These rules hold for invitations and for changes to existing members.

- Nobody grants a clearance above their own. An admin cannot give someone a clearance higher than the admin's own.
- Only an owner grants the owner role, and only an owner can change, suspend or remove an owner.
- Making someone an admin or owner, or raising their clearance, needs a browser session.
- The clearance must be the rank of an existing level.
- Changing a role or clearance is recorded in the audit log (`member.change_role`, `member.change_clearance`), and so is limiting someone to some projects (`member.change_projects`).

A sensible default is the lowest clearance that lets the person do their job. Clearance gates everything the person can read, including answers and agent access, and a person with a high clearance who joins a project can read all of it up to that level.

## Change a role or clearance

On **People**, open a member: **Role and clearance of** the person sets both, and changes apply at once. Through the API, `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}` takes any of `role`, `clearance_rank`, `status`, `all_projects` and `projects`, which replaces the projects the person is added to. Access is computed on every request, so the change takes effect immediately.

An owner shows a clearance of 2147483647 in the member list. That number means unlimited.

## See who can access what

`GET /api/v1/workspaces/{workspace_id}/members` lists every member with role, clearance, status, whether the account is active, and the date they joined.

**Settings**, **Access** is the access overview: pick a person or a project. Through the API it is `GET /api/v1/workspaces/{workspace_id}/access`. It answers two questions from one answer.

- What can this person see? Find the member. It lists the projects they reach, each with their effective role in that project, and their clearance. They read those projects up to that clearance.
- Who can see this project, and up to which level? Read down the same answer for one project: every member who has it in their projects reads it, each up to their own clearance.

The overview lists each project with its visibility and default level. A member who is suspended, or whose account an instance admin deactivated, has an empty list of projects: they reach nothing.

The overview is computed with the same rules that every search, page and answer uses, so it shows what the person actually gets, not what the settings suggest.

## Suspend, reactivate or remove someone

On **People**, **Suspend** takes access away and keeps the membership, and **Remove from workspace** removes it. Through the API, use `PATCH .../members/{user_id}` with `status` set to `suspended` to take access away and keep the membership. The person stays in the member list, their projects and role are kept, and `status` set to `active` brings them back. A suspended member has no access to the workspace at all.

Use `DELETE /api/v1/workspaces/{workspace_id}/members/{user_id}` to remove a member. Their project memberships go with it. They can be invited again later.

Both actions have the same effects:

- Access ends at once, because it is computed on every request.
- Every access token of that person that is tied to this workspace is revoked, meaning tokens scoped to it or limited to its projects. They stay revoked if the person comes back. The audit event records how many were revoked.
- Their personal connections in this workspace pause, with the message that the owner no longer has access. See [connections](connections.md).

A person's other workspaces are not affected. To end someone's account on the whole instance, an instance admin deactivates it: see [the instance admin](../operate/instance-admin.md).

### The last owner

The last active owner of a workspace cannot be demoted, suspended or removed. Syna answers 409 `member.last_owner`. Make someone else an owner first.

### Leaving a workspace

Any member can remove themselves with the same `DELETE` route. A token limited to projects cannot do this.
