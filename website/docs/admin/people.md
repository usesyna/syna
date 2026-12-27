---
title: People
description: Invite people, choose their role, their projects and their clearance, see who can reach what, and suspend or remove someone.
---

This page is for the owners and admins of a company workspace. It covers how people join, how you decide what they can do and read, how you check who has access to what, and how you take access away. For the ideas behind roles and levels, read [roles, levels and projects](../concepts/access.md).

Everything here is in **Settings, People and access** (**Settings** is in the account menu at the bottom of the sidebar). Every member can open the page and see who is in the workspace: people who do not manage it see what the others can do and their own access, and change nothing. People from outside the company who only take part in some channels are [guests](guests.md).

## Roles

Every member of a workspace has one role. Settings says it in plain words; the API uses the name in code.

| Role | In Settings | What the person can do |
| --- | --- | --- |
| `owner` | **Owns it** | Everything an admin can do, with unlimited clearance. Only an owner can make somebody an owner or an admin, change them, or give [duties](who-can-do-what.md#duties). |
| `admin` | **Manages** | Manage settings, members, levels, projects, connections, models, public links and read the audit log. Reaches every project, private ones included. |
| `editor` | **Writes** | Create and edit content. Can add personal connections. |
| `viewer` | **Reads** | Read, search, ask and use agents in read mode. |

Alongside the role, every member has a clearance: the highest confidentiality level they can read. In Settings it is the limit called **Confidential things**. A person reads something only when they can reach its project and its level is within their clearance. Owners have unlimited clearance. See [projects and levels](projects-and-levels.md) for how levels work.

To let somebody look after the people, the AI or the security without managing everything else, give them a [duty](who-can-do-what.md#duties). Who can create projects, publish, export or connect apps is in [Who can do what](who-can-do-what.md#what-each-person-can-do).

A personal workspace has one member and takes no invitations.

## Invite people

1. Open **Settings, People and access**, and choose **Invite someone**.
2. Enter one or more e-mail addresses, separated by commas, and choose **What they will be able to do**: **Read**, **Write** or **Manage**.
3. Under **Which projects they will see**, leave **All the ones open to everyone**, and tick the private ones they join too, or choose [**Only the ones I choose**](#let-someone-see-only-some-projects). Whoever manages opens every project, so there is nothing to choose.
4. Under **Advanced**, **Confidential things** sets the highest level they read. It starts at the level new things get in the default project.
5. Read **What they will see**, at the bottom of the dialog, then choose **Send the invite**.

When the server sends e-mail, each person receives their link, and you can still choose **Copy the link**. When it does not, the links stay on the screen: copy them and hand them out yourself.

The person opens the link and creates an account with a name and a password, or signs in and joins if they already have one.

### Read the summary

![The invite dialog: Marta can write, sees only the Engineering project, and a summary at the bottom says so](/assets/screens/invite.png)

**What they will see** changes with every choice above it, and says in words what the person gets:

- which projects they will open, by name, and whether they will read, write or manage there;
- what they won't see: "not even in search, in chat or in Syna's answers";
- a warning when the limit is too low for a project, for example "In Finance things start at Restricted: with this limit they won't read them". **Raise the limit to Restricted** fixes it on the spot.

If the summary says something you did not mean, change the choice before you send the invite.

### Let someone see only some projects

Choose **Only the ones I choose** for a contractor, a new colleague or anyone who needs one project and not the rest. Nothing is ticked at first, and you pick at least one project. Then:

- They do not see the other projects, open ones included, in the sidebar, in search, in Ask Syna or through their agents. The public channels of those projects are not there for them either.
- A project created later stays closed to them, even when it is open to everyone, until someone adds them.
- They still see who is in the workspace, and can write to them. To keep the names hidden too, tick **This person is external**.

### Invite someone from outside the company

A contractor who works in a whole project needs an account like a colleague, and no business knowing who else works for you. Choose **Only the ones I choose**, then tick **This person is external**. An external person:

- opens only the projects you chose, and those of the [groups](#groups) they are in;
- sees only the people who open one of those projects or share a conversation with them. Anybody else has no name for them: not in the list of people, in mentions, in the choice of a person in a table, in search, in presence, in Syna's answers, in exports, through an access token or through an agent;
- reads or writes: they cannot manage the workspace nor a project, look after a group, or be in a group that manages a project.

Two things to know. In a project open to everyone they see the names of everybody who opens it, so give them a private one: the invite says it. And what people wrote stays as it was written: if a colleague typed a name in a page or a message the external person reads, they read it. The text that Syna keeps of a conversation also carries the names of who spoke in it.

For somebody already here, open their line in **People** and tick **This person is external**. For someone who needs only a channel or a single page, a [guest](guests.md) is enough.

Owners and the people who manage the workspace always see everything. If someone limited starts to manage, they open every project; if they stop, the limit counts again.

Through the API, create an invitation with `POST /api/v1/workspaces/{workspace_id}/invites`. The fields are:

| Field | Meaning |
| --- | --- |
| `email` | The address of the person. The account that accepts must use this address. |
| `role` | `owner`, `admin`, `editor` or `viewer`. |
| `clearance_rank` | The rank of an existing level. The person reads up to it. |
| `projects` | Optional list of `{project_id, role}`. The person joins these projects when accepting. A `role` of `admin`, `editor` or `viewer` replaces their workspace role inside that project. Leave it empty to keep the workspace role there. |
| `all_projects` | `true` by default. `false` limits the person to `projects` and those of their groups: they do not reach the other projects open to the workspace, nor those created later. At least one project is needed then. |
| `group_ids` | Optional list of groups the person is put in when accepting. |
| `is_external` | `false` by default. `true` marks a person from outside the company. It needs `all_projects` set to `false`, and the role `editor` or `viewer`. |

`POST /api/v1/workspaces/{workspace_id}/invites/preview` takes the same fields without the email and says what the person would have, groups included. Nothing is sent.

To invite several people with the same role, clearance and projects, use `POST /api/v1/workspaces/{workspace_id}/invites/bulk` with a list of 1 to 100 emails. Addresses that already belong to a member are skipped and listed in the answer.

### Send the link

The answer to a creation carries `link`, in the form `<SYNA_PUBLIC_BASE_URL>/invite/<token>`. Syna keeps only a hash of the token, so it cannot show the link again. Copy it and send it to the person through any channel you trust. If you lose it, make a new one (see below).

The link is valid for `SYNA_INVITE_LIFETIME_DAYS` days, 7 by default. The person opens it, and either creates an account with a name and a password or, if they already have an account with that email, signs in and joins. A person whose address matches an existing account must sign in first, because Syna will not create a second account for the same address. Someone who signs in with a different address cannot use the invitation.

### Manage pending invitations

Pending and expired invitations are the **Invites** of **People and access**. Open one to read what the person will open and when the link expires, to **Make a new link** (the previous one stops working at once and the expiry starts again) or to **Withdraw the invite**.

Rows of databases can be [assigned to someone invited](../use/databases.md#assign-to-someone-who-has-not-joined-yet). They follow the invitation when it expires, gets a new link or is sent again to the same address. When you withdraw it, Syna says how many rows you can see are assigned to the person and asks whether to pass them to a member or leave them unassigned. The choice applies to every database of the workspace, also those you cannot open. It is about the rows there are: templates and rules stop giving work to the person and give it to nobody in their place, and a rule that names only that person is paused, with a notification to its owner. A person invited again after that starts with nothing assigned.

Someone invited can also be [mentioned](../use/comments.md#mention-someone-who-has-not-joined-yet) in pages, comments and open channels. They hear of it once they join, if they can open the place. Withdrawing the invitation leaves those mentions without a name.

Through the API:

- List them with `GET /api/v1/workspaces/{workspace_id}/invites`. Each shows the email, role, clearance, projects, who invited, and when it expires.
- Read how many rows are assigned to the person with `GET /api/v1/workspaces/{workspace_id}/invites/{invite_id}/assignments`. Only the rows you can read count.
- From a browser session, withdraw one with `DELETE /api/v1/workspaces/{workspace_id}/invites/{invite_id}`. Add `?reassign_to=<user id>` to pass the rows to a member who is not a guest, or `?assignments=clear` to leave them unassigned. Without either, an invitation with rows you can read is not withdrawn and the answer is `409` with the code `invite.has_assignments` and the count in `params`. If the only rows assigned are ones you cannot read, the answer never says so: the invitation is withdrawn and they are left unassigned.
- Replace a lost link with `POST /api/v1/workspaces/{workspace_id}/invites/{invite_id}/regenerate`. The previous link stops working, the new one is shown once, and the expiry restarts.
- A new invitation to an address that already has a pending one replaces it.

### What needs a browser session

Inviting anyone and making a new link need a signed-in browser session, whatever the role and the clearance. An access token is refused with `auth.session_required`. The same holds for giving more privileges to someone who is already a member (see below).

## Choose a role and a clearance

These rules hold for invitations and for changes to existing members.

- Nobody grants a clearance above their own. An admin cannot give someone a clearance higher than the admin's own.
- Only an owner makes somebody an owner or an admin, and only an owner can change, suspend or remove an owner.
- Who has the duty **People** gives no more than they have themselves: see [duties](who-can-do-what.md#duties).
- Making someone an admin or owner, giving a duty and raising a clearance need a browser session.
- The clearance must be the rank of an existing level.
- Changing a role or clearance is recorded in the audit log (`member.change_role`, `member.change_clearance`), so is limiting someone to some projects or marking them as external (`member.change_projects`), and so is a last day (`member.change_end`, `project_member.change_end`).

A sensible default is the lowest clearance that lets the person do their job. Clearance gates everything the person can read, including answers and agent access, and a person with a high clearance who joins a project can read all of it up to that level.

## Change what someone can do or see

In **Settings, People and access**, open the line of the person:

- **What they can do**: **Reads**, **Writes**, **Manages** or **Owns it**.
- **Which projects they see**: the same two choices as in the invite. Switching to **Only the ones I choose** starts from the projects they see today. Before you **Save**, a sentence says what they gain and what they lose.
- **Confidential things**: the highest level they read.

Changes apply at once. You can also start from a project: choose **By project** above the list to see who opens each one and who doesn't, and **Add** or **Remove** people there. In the settings of a project, [**People of the project**](projects-and-levels.md#project-members-and-project-roles) does the same.

Through the API, `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}` takes any of `role`, `clearance_rank`, `status`, `all_projects`, `is_external`, `ends_on` (the last day, as `2027-03-31`) and `projects`, which replaces the projects the person is added to. Access is computed on every request, so the change takes effect immediately.

An owner shows a clearance of 2147483647 in the member list. That number means unlimited.

## Groups

A group opens the same projects to several people. Whoever joins it sees them, whoever leaves it no longer does, and nobody has to remember eight projects one by one. Groups are in **Settings, People and access**, under **Groups**.

1. Choose **New group**, give it a name such as Sales, and pick its people. A new group opens nothing.
2. Open its line. Under **What it opens**, add the projects and choose for each one **Reads**, **Writes** or **Manages**.
3. Read the sentence above **Save**: "14 people will open Offers and be able to write. Sara and Luca will no longer open Prices." Syna works it out before anything changes. If something else changed while you were reading, it asks you to read again. If somebody else saved the group meanwhile, nothing of theirs is lost: **Add mine** puts your changes on top of theirs, **Keep theirs** drops yours. Whoever either of you took out stays out.

A group can also give something in every project its people open, not only in its own: **In the whole workspace** makes them write, **Confidential things** raises the level they read. The screen says so, because it is easy to give more than you mean.

A group only adds. Somebody who writes in the workspace goes on writing in a project that the group opens for reading, and what you gave a person by hand stays when they leave the group. Somebody in two groups has the higher of the two.

- **Who looks after it.** The star next to a person puts them in charge: they add and remove people, and nothing else. They do not choose what the group opens, nor who else is in charge.
- **Nobody puts themselves in.** Only an owner can add themselves to a group that opens something, or raise what they get from one.
- **Suspended people** stay in the group and receive nothing until they are reactivated.
- **How many.** A group has at most 200 people. Somebody who accepts an invite into a full one joins the workspace without it, and a notification tells the admins and who looks after the group.
- **Mentions.** Every group can be mentioned in conversations with one word, such as `@sales`. The groups you already had for mentions are here too, and they open nothing until you add a project.
- **Tokens.** An access token cannot create a group that opens something, nor change one.

Deleting a group says first who loses what. Messages that mention it keep the word, which reaches nobody.

### See where an access comes from

Open the line of a person. **Why they open them** lists each project with the reason: "Writes, because they are in Sales", "Writes, open to everyone", "Reads, opened by Paola". Below are the groups they are in.

## Access that ends

A stay can have a last day: in the workspace (**Until when**, in the line of the person), in one project (**Until…** next to the project, or in **People of the project**) and in a group (**Until…** next to the person). The access works through that day and ends at midnight, in the time zone of the workspace.

A week before, Syna tells the person and whoever looks after it: who manages the workspace, the project or the group. When the day comes:

- the projects, the pages open on a screen, the notifications to their devices and the answers being written stop within a minute;
- agents working for that person stop, and their access tokens for this workspace are revoked. Extending the stay later does not bring the tokens back;
- the person becomes suspended when the stay in the workspace ends. **Reactivate** brings them back, without an end. Moving the last day once it has passed does not: it is already over, so reactivate them first.

What already left Syna stays out: a file somebody downloaded, a text somebody copied, an e-mail already sent.

An owner cannot have an end. Nobody extends their own.

## Requests for access

Someone signed in who opens an address they cannot see gets one page: "It does not exist, or you cannot open it". It says the same whether there is something at that address or not, before and after they ask. **Ask for access** sends a request, with a note if they want to add one.

The request reaches the inbox and the bell of who can answer it:

- for something in a project, who manages the project;
- for a page or a channel kept for some people, who may share it;
- where none of them can let the person in, the administrators of the workspace who can, and otherwise an owner;
- for something above the person's confidentiality limit, the owners as well: only they can let the person in.

Who answers has these choices:

- **Let them read it**, with a last day if they want one. For most pages this opens the whole project for reading, up to the person's confidentiality limit, and the request says so. When their limit is too low, only an owner can say yes, and the request says that the limit goes up in every project;
- **Add them to a group** that opens it, among the groups they may add people to. Syna first says what the group gives. A group that raises the person's confidentiality limit is offered only to an owner;
- **No**. The person is not told, and asking again for the same thing reaches nobody for 30 days.

If what is asked for was moved or its level changed after the request was opened, the answer gives nothing and Syna shows the request again as it is now.

A request closes by itself when the access arrives in another way, or when the person leaves or the thing is deleted. One that nobody answers in 60 days closes too, without a word to the person, who can ask again. Asking again for the same thing joins the open request. Each person can send 10 requests an hour and have 20 open.

Nobody answers their own request. Agents, bots, access tokens and apps neither ask nor answer. Requests from people outside the workspace go nowhere, and the page does not tell them so. Direct messages and private groups cannot be asked for.

The audit log records that a request was made and how it ended, with the title only for those who can open the thing.

## What people report

Anyone can choose **Report** on a message, a comment or a page of somebody else, from its **...** menu, and on a person, from their profile. They choose a reason (spam, harassment or hate, dangerous or illegal, something else) and can add a note.

A report reaches the owners and admins of the workspace who can read the thing, as a notification and in their **Inbox**. From there you can:

- **open** the message, comment or page where it is;
- **delete** it, or move the page to the trash, when you are allowed to. This also closes the report;
- **close it as dealt with**. It goes from the Inbox of the other managers too, and the note is deleted.

Syna never tells the person reported who reported them, and who reports is not told how it ended. A report about an owner or an admin goes to the others, and the person it is about sees nothing of it, not even in the audit log. When nobody else can receive it, the dialog says so before anything is sent.

A report never opens what you cannot read. If your level or your projects do not reach the thing, you do not receive the report and do not learn that there is one. Direct and group conversations are different: no manager reads them, so whoever reports a message from there sends a copy of that one message, and the dialog tells them so. The copy is deleted when the report is closed.

Each person can have one open report for the same thing. Reporting it again adds to the first.

## Review who has access

Access given for a good reason tends to stay after the reason is gone. A review asks the people who know to look at each name again. It is off until an owner turns it on.

An owner opens **Settings, People and access, Advanced, Review of who has access** and chooses every 3, 6 or 12 months, or presses **Start one now**. Turning it on starts nothing on that day: the line says when the first one begins.

A review writes down who has what on the day it starts, in three kinds of lists:

| List | Who is in it | Who answers |
| --- | --- | --- |
| Each group | Everybody in the group | Who is responsible for it |
| Each private project | Who was added to it by hand | Who was given its administration |
| Who manages the workspace | Owners, admins and people with a duty | The owners |

People who open a private project through a group are in the list of the group. People who are suspended have no access and are left out.

Who has to answer finds it in the inbox and in the bell, and chooses for each person:

- **Keep**: nothing changes;
- **Remove**: the person leaves the group, or the project, or stops managing the workspace. In the last case they stay as an editor. It happens at once, after a confirmation.

Nobody answers for themselves. Another responsible person or an owner does it, and an owner also answers for the people responsible for a group. Only when a workspace has a single owner can that owner confirm their own place, and they cannot remove it.

After one week without an answer there is a reminder, after two weeks another, and after three the list passes to the owners. When the responsible person leaves, who takes their place gets the list, or the owners if nobody does. Owners see every list from the start and can answer at any time.

**Silence never removes anybody.** Who was not answered for keeps what they have, and the review says so. A review ends when every person has an answer, or when the next one starts. A project that is in the trash when the review ends counts as not checked: restored, it opens to the same people as before. The owners then find a notice in the inbox, which opens how it went.

Owners download each review as a CSV file from the same line: who had what, the answer, who gave it and when. For who no longer has a project by hand, it also says whether they still opened it through a group. It can serve as evidence of access reviews for ISO 27001 or SOC 2. The audit log records when a review starts and ends, and each removal like any other.

## See who can access what

`GET /api/v1/workspaces/{workspace_id}/members` lists every member with role, clearance, status, whether the account is active, and the date they joined.

In the app, the list of **People** says what each person does and how many projects they see, **By project** turns it around, and **Who sees what**, under **Advanced**, is a table of people and projects. Through the API the access overview is `GET /api/v1/workspaces/{workspace_id}/access`. It answers two questions from one answer.

- What can this person see? Find the member. It lists the projects they reach, each with their effective role in that project, and their clearance. They read those projects up to that clearance.
- Who can see this project, and up to which level? Read down the same answer for one project: every member who has it in their projects reads it, each up to their own clearance.

The overview lists each project with its visibility and default level. A member who is suspended, or whose account an instance admin deactivated, has an empty list of projects: they reach nothing.

The overview is computed with the same rules that every search, page and answer uses, so it shows what the person actually gets, not what the settings suggest.

## Suspend, reactivate or remove someone

Open the line of the person in **People**: **Suspend** takes access away and keeps the membership, **Reactivate** gives it back, and **Remove from the workspace** ends the membership. Through the API, use `PATCH .../members/{user_id}` with `status` set to `suspended` to take access away and keep the membership. The person stays in the member list, their projects and role are kept, and `status` set to `active` brings them back. A suspended member has no access to the workspace at all.

Use `DELETE /api/v1/workspaces/{workspace_id}/members/{user_id}` to remove a member. Their project memberships go with it. They can be invited again later.

Both actions have the same effects:

- Access ends at once, because it is computed on every request.
- Every access token of that person that is tied to this workspace is revoked, meaning tokens scoped to it or limited to its projects. They stay revoked if the person comes back. The audit event records how many were revoked.
- Their personal connections in this workspace pause, with the message that the owner no longer has access. See [connections](connections.md).

A person's other workspaces are not affected. To end someone's account on the whole instance, an instance admin deactivates it: see [the instance admin](../operate/instance-admin.md).

### The last owner

The last active owner of a workspace cannot be demoted, suspended or removed. Syna answers 409 `member.last_owner`. Make someone else an owner first: a workspace can have more than one.

### Leaving a workspace

Anyone can leave: open your own line in **People** and choose **Leave the workspace**. Through the API, any member can remove themselves with the same `DELETE` route. A token limited to projects cannot do this.
