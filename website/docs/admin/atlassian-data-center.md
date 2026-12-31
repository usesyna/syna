---
title: Move from Confluence and Jira Data Center
nav: Confluence and Jira Data Center
description: Bring a whole Confluence or Jira Data Center into a workspace from its own backup, see what comes across before anything is written, keep who reads what, and take it out again.
---

An owner or an admin of a workspace can bring in a whole Confluence or Jira, Server or Data Center, from the backup the product makes of itself. Spaces become projects with the same tree of pages. Jira projects become projects with their issues in a database. This is a one time move, with no connection to the old server. For sites on Atlassian Cloud, use the [Confluence](../connectors/confluence.md) and [Jira](../connectors/jira.md) connectors.

## Make the backup

**Confluence.** In the administration, open **Backup and restore** and back up the whole site with its attachments. Take the zip as it is. The export of a single space works too, but it does not say who is in each group, so less of it can be opened to people.

**Jira.** In the administration, open **System**, then **Backup system**. Jira leaves a zip in the `export` folder of its home. The files people attached are not in it: copy the `data/attachments` folder of the home too.

## Give it to Syna

In a project, choose **New**, **Import…**, then **Confluence or Jira**. Only the owner and the admins of the workspace see it there. The same page opens from **Settings, Chat and calls**, beside **Confluence and Jira**. If you have both, bring in Jira first: the pages of Confluence can then link to its issues. There are two ways:

- **Upload the zip**, up to 4 GB unless the operator changed the limit.
- **Take it from the server**, for a larger backup and for the files of Jira. The operator puts the backup in a folder of the server, as the zip or unpacked, with the attachments of Jira in a folder beside it. See [Large backups](#large-backups).

Give the files of Jira the first time. An issue that is already here is left as it is, so a second import does not add its files.

Two things a backup may not say, and you can:

- **The time zone of the old server.** With the wrong one, dates are some hours off.
- **Whether people in a group inside another group counted.** It changes who reads. When in doubt, leave it as it is: fewer people read.

You can change both after the backup is read, and read it again. What you chose stays.

## Look before you confirm

Syna reads the backup in the background and writes nothing. You then see how many spaces, pages, versions, comments and files there are, and what does not come across as it was, each with its reason and its count. If the backup is so large that not every text can be read in time, the review says on how many pages or issues it counted what changes inside a text. Below that you choose:

- **Which spaces or projects**, and the [level](projects-and-levels.md) of each. Personal and archived ones are not chosen until you choose them. Beside each one you see who will read it. In Jira, people who read only the issues they reported, have in charge or are named in are counted apart.
- **Who could still log in**, when the backup does not say it, as that of a single space. Until you say that all the people it names could, none of them comes in by their address, now or when they join, and a space that only they read stays out. You can take the answer back until you confirm. If you know that somebody had left, leave it off and match the groups instead.
- **Who is who.** Members with the same address as in the source are matched. You can match the others by hand. That puts their name on what they wrote and opens nothing, not even to them.
- **Groups the backup does not explain.** Say which group of the workspace each one is, or leave it: it lets nobody in.

Only the person who started an import sees this page, the report and the document of parity. The other admins see that the import exists, and can remove it.

## Who reads what

Nobody reads in Syna what they could not read in the source. This includes the admins of the workspace and whoever runs the import. They see the project, because they manage every project, but not the pages or issues they could not open before.

Who runs the import does read the names of the spaces, projects and groups of the backup, and of the workflows and custom fields of Jira, also of those they could not open there: they are needed to choose what comes in and to match the people, and the report uses them.

- A person is let in by the address of their account, which must be the one the source has for them. Someone who was no longer active there reads nothing. Guests are not let in.
- Who has no account yet gets in on the day they join with that address. Nobody is invited. An admin who invites an address is given the link of the invitation, and whoever uses that link has the account: invite people only at an address of theirs, or let them in with [single sign-on](../operate/single-sign-on.md), where their company says who they are.
- Who could edit a space edits the project, and who administered it manages it. The others read.
- A restricted page is open to the same people. A restriction for a group is for the people who are in the group now: someone who joins it later has to be added.
- A page only some of the editors could edit comes in locked, for everybody. Its restriction to edit is not told person by person.
- An issue with a security level, or that only its reporter or assignee could open, is open to the same people. A comment kept for a role or a group is on a page of its own inside the issue, for them alone.
- The level you choose still counts: who has a lower clearance does not read, and the page tells you how many they are.

A space that everybody with an account could read is open to those who had an account there and have one here. You can open it to the **whole workspace** instead. Syna first tells you how many people will read it, and how many of them could not before.

When the backup does not say who read a space, the space stays out until you match one of its groups or say that everybody read it. The same goes for the projects of an old Jira whose backup does not say which groups could log in. The review also says how many of the spaces you chose come in with nobody here who reads them yet. A page or an issue nobody could open here is not created, and the review says how many there are. To bring it, give it a reader in the source and make the backup again.

If you make the import again, new pages follow these rules, in a project that keeps the people it has now.

## What comes across

| In Confluence | In Syna |
| --- | --- |
| Spaces and trees of pages | Projects with the same tree. |
| Blog posts, templates | Pages under a page of their own in the project. |
| Versions | The history of the page, with authors and dates. |
| Comments, also on a passage | Comments. An answer to an answer is in line with the others. |
| Attachments | Files of the page. |
| Links between pages | Links to the same pages here. What did not come keeps its old address. |
| Labels | Written at the end of the page. |
| Boxes, code, expands, tabs, columns, status, formulas | The blocks of Syna. |
| Another page included in this one | A copy of its text, as it was in the backup. |
| Links to issues of Jira | Links to the same issues here, if that Jira was brought in first. |
| draw.io, Gliffy and Balsamiq diagrams | The picture kept among the files of the page. |
| Lists made by a macro (reports, content by label, lists of issues) and other macros | A note with the name of the macro. |

| In Jira | In Syna |
| --- | --- |
| Projects | Projects, each with a database of its issues. |
| Issues and their fields | Rows with a page each. A field with no place in a database is text. |
| Workflows | The statuses, and the [moves allowed](../use/status-moves.md) between them: only the changes the workflow had, for the people it allowed. Fields a transition asks for are asked here too. What Syna does not know in a transition is left out, and the report says it. |
| Comments, attachments, links, sub-tasks, epics | On the issue. Work logged is a conversation of the issue. |
| History of an issue | **What changed before the import**, under the issue. |
| Sprints | A database of their own, linked to the issues. |
| Boards and filters | Views, when a view can say the same. |

Dates and authors are kept. The name of someone who has no account stays on what they wrote, followed by **from the import**. It is a name and not a member.

Nobody gets a notification and no automation starts.

## What does not come across

- **Drafts and what is in the trash.**
- **Permissions on the whole site and settings of the product.** Syna has its own [roles](who-can-do-what.md).
- **Likes, who follows what, favourites and profiles.** People choose again what to follow.
- **Data of apps**, unless it is in the text of a page or in the field of an issue.
- **Scripts and automation**: ScriptRunner, Automation for Jira, and the conditions of a workflow that Syna does not know. Nothing translates a program. The review counts the scripts and the rules of the backup, also the rules that were turned off: make again those you still need, as [rules](../use/rules.md) under **Automations**. The transition stays, and the report names what is no longer checked.
- **Boards and filters that a view cannot say**, such as a search in the text or in the history.

## While it runs

You can close the page. Each space opens to its readers when everything in it is there. If the import stops, it goes on by itself. If it fails, the page says why, and **Resume** goes on from there without writing anything twice.

At the end, the report says what became of each single thing: here the same, here in another form, or left out, with the reason. You can search and filter it. A comment, a file or a version is told by the page it is on, if you may read that page: if not, you see only its id in the source. People and spaces have the name they have here, if you may know of them. People without an account are told by their id: Syna does not keep their names after you confirm.

### The document of parity

At the end Syna can also make a document that proves what came across. It counts again, from the backup and from the workspace, and compares the two. What it does not count again, it repeats from the report and says so. The document is signed by the instance, names things by their id and has no title or text of a page, and comes with a small program that checks it without Syna. It takes a while on a large backup: you can turn it off before you confirm. Only the person who started the import can download it.

Whoever has only the document cannot find out whether a name or a phrase is in it. Who operates the server can print a secret that allows it, with `syna atlassian key --import <id>`: give it only to who may read the whole backup.

## Do it twice

Import a later backup of the same site to add what is new. Pages and issues that are already here are left as they are, even if they changed in the source since.

The uploaded backup is deleted when the import and its document are done, when you discard it, or after 14 days without a choice. A backup in the folder of the server is only read, and stays there.

## Remove an import

**Remove the import** deletes for good everything it brought in. What people changed or commented since stays, with the pages that hold it, and Syna tells you how much that is before you confirm. Backups of the instance keep the rest until they rotate.

## Large backups

This part is for who operates the server. A backup larger than the limit of an upload is taken from a folder, which Syna only reads.

1. Set `SYNA_ATLASSIAN_BACKUPS` in `.env` to a folder of the server, such as `/srv/atlassian-backups`, and run `docker compose up -d --wait`. Without it, the folder is the Docker volume `atlassian-backups`.
2. In it, make a folder for the workspace, named with its id. The import page shows the name. Each workspace sees only its own.
3. Put the backup there. For Jira, put the folder of the attachments beside it. The files must be readable by user id 10001.

While it works, Syna keeps an index about as large as the XML of the backup in the volume `atlassian-work`, and removes it at the end. Leave room for it, and for the files in the volume `storage`.

| Setting | Default | What it limits |
| --- | --- | --- |
| `SYNA_ATLASSIAN_IMPORT_MAX_MB` | 4096 | Size of an uploaded backup, in megabytes. With the proxy of the stack, 4096 is also the most. |
| `SYNA_ATLASSIAN_IMPORT_MAX_ATTACHMENT_MB` | 1024 | Size of one attachment, in megabytes. A larger one stays as its name. |

To know what is in a backup without importing it:

```bash
docker compose exec worker syna atlassian analyse /var/lib/syna/atlassian/<workspace id>/backup.zip
```

It uses no database and no network. For Jira, add `--attachments` with the folder of the files.

### Import from the command line

The same program imports a backup without the page, and goes on from where it was if you stop it:

```bash
docker compose exec worker syna atlassian import <backup> --workspace <address> --as <email of an admin>
```

What the page asks is an option here, off until you write it: `--open` for the spaces that are for the whole workspace, `--people-still-active` when the backup does not say who could still log in, `--accept-unknown-restrictions` when it has restrictions that do not say which page they are for. `syna atlassian import --help` lists the others.

To bring in several customers, each in a workspace of its own, write a file and give it to `syna atlassian batch`. The paths start from the folder of the file:

```toml
integrator = "Studio Uno"
admin = "ops@example.com"
output = "documents"

[[customer]]
name = "Alfa"
workspace = "alfa"
backups = ["alfa/confluence.zip", { path = "alfa/jira.zip", attachments = "alfa/data" }]
people = "alfa/people.csv"
people_still_active = true
```

A workspace that is not there is made. The people in `people.csv` who have no account are invited. A customer that fails leaves the others alone, and the same command tries it again.
