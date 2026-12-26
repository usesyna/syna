---
title: Rules and living blocks
nav: Rules
description: Let Syna summarise, extract facts, label, write digests and keep sections of pages up to date, under the access of the person who owns each rule.
---

A rule tells Syna to do something on its own when something happens: summarise every long imported item, extract facts from new tickets, label incoming content, write a weekly digest, or keep a section of a page answering a question. Each rule has a trigger, optional conditions and one action.

## Where rules live

Rules are on the **Automations** tab: of a project for its own rules (the tab also lists the workspace-wide rules that run there), or of **All projects** for every rule you can see. A rule started from a project's tab belongs to that project.

## Who can manage rules

- Editors of a project create and change the rules of that project.
- Admins create and change workspace-wide rules.
- Members see the rules that act on content they can read.

A rule runs with the access of its owner: the person who created it or last changed what it does. Access is checked again on every run, so a rule never reads more than its owner can read at that moment. If you change what a rule does, it runs with your access from then on.

A rule that an agent wrote or changed through the [agent server](../develop/agent-server.md) also stays within the limits of the token that wrote it: its workspace, projects, level and conversations. The limits stay when the token expires or is revoked, and the rule keeps running. When you disconnect an app that wrote running rules (**Settings, Agents and apps**, **Connected apps**, **Disconnect**), turn on **Stop those too** if its access may be in the wrong hands: they are then paused. The owner of a rule can **Remove the agent's limits** from a browser, and it then runs with their full access.

## Triggers

| Trigger | When the rule runs |
| --- | --- |
| Memory item | An item is created or its content changes. Changes are grouped for 30 seconds by default. |
| Page | A page changes, or one given page. Edits are grouped for 2 minutes by default, since people type continuously. |
| Schedule | Daily or weekly at a time, or every 15 to 10,080 minutes. Times are in the workspace's time zone. |
| Manual | Only when someone runs it. |

People who can change a rule can also run it on request: a rule that acts on items processes what changed since its last run, and a rule that writes a page refreshes it. Content written by a rule never triggers another rule, so rules cannot set each other off in a loop.

## Conditions

Conditions narrow which items a rule acts on. Empty conditions match everything.

- projects;
- kinds (`source`, `fact`, `page`);
- source types to include or to exclude;
- connections;
- a range of levels;
- labels (any of them);
- a piece of text in the title or the body, up to 200 characters, ignoring case.

## Actions

| Action | What it does | Needs a model |
| --- | --- | --- |
| `summarise` | Writes a short summary on items longer than a given length (by default, items over 1,500 characters, in up to 60 words). | Yes |
| `extract_facts` | Proposes facts with the item as evidence (up to 8 by default). The project's review mode applies. | Yes |
| `classify` | Adds labels from a closed list of up to 30. The model may answer that none applies. | Yes |
| `digest` | Writes what changed since the last run into a page, or posts it in a channel, with citations. | Uses one when available |
| `notify` | Notifies chosen people who can read the item, or posts a message about it in a channel. | No |
| `connection_action` | Calls a write-back action of a connection, such as creating an issue, with inputs filled from the item. | No |
| `living_block` | Keeps a block of a page answering an instruction. See [Living blocks](#living-blocks). | Yes |

`notify` and `connection_action` work only with a memory item or page trigger. A connection action may only send content from the connection's own project or from a project open to the whole workspace. For connections, see [Connections](../admin/connections.md).

### Posting in a channel

A digest or a notification can go to a channel you can read. In the rule editor, a digest has **In a channel** next to the page choices, and a notification has **Also post in a channel**; then pick the channel. A digest posts what changed, with its sources; a notification posts a link to the item. Through the API it is `target: "channel"` with a `conversation_id` on a digest, and a `conversation_id` on a notification.

Only items every reader of the channel can read are posted: from the channel's project or a project open to the whole workspace, at or below the channel's level, never content of another private audience. What does not qualify is skipped, and the run history counts it. The editor refuses a channel that can never receive what the rule produces, and says why:

- a guest is in the channel (guests read nothing of the memory);
- the channel is read by people who cannot read the rule's project;
- the channel's level is lower than every item the rule reads;
- it is a direct conversation or an archived channel.

In the channel, the message carries the **Integration** label, like messages of incoming webhooks and connections: it was not written by a person. What a rule posts never goes into the memory, notifies nobody (mentions and links in it stay plain text), and starts no rule. If the channel is later archived or goes out of reach, the run says so and posts nothing.

### What rules write, and who can read it

Rules follow the rule that derived content never widens the audience:

- Summaries and labels live on their item, with its project and level.
- Facts live in the project of their evidence, at the highest level among it, and follow the project's review mode. See [Memory](memory.md#facts).
- Digests and living blocks only use content that every reader of their page can read.
- Items above the workspace's external processing ceiling are never sent to a model; the run counts them as skipped. See [What leaves Syna](../concepts/what-leaves.md).

Text from sources is treated as data in every prompt, and the model's output is checked against a strict shape. A model never chooses the action, the recipients or the connection. See [Trust rules](../concepts/trust-rules.md).

## Recurring rows

A database can create a row every day or every week: see [Databases](databases.md#rows-that-come-back). Its time is in the workspace's time zone, daylight saving included.

## Default rules

Every workspace starts with four rules, owned by the first owner of the workspace:

| Rule | What it does | Enabled |
| --- | --- | --- |
| Summarise long items | Summarises long source items when they are created or change. | Yes |
| Extract facts from imported items | Extracts facts from sources that were not written by hand in Syna. | Yes |
| Classify by type | Labels new sources as `decision`, `incident`, `bug`, `feature request`, `question`, `meeting notes`, `how-to` or `announcement`. | Yes |
| Weekly digest per project | Writes a digest page in every project, on Mondays at 08:00. | No, because it creates a page in every project. |

Default rules can be edited, disabled and restored to their default, but not deleted. Syna tells you when a default rule differs from its default.

## When a rule does not run

A rule can be in one of these states:

| State | Meaning |
| --- | --- |
| `active` | It runs on its trigger. |
| `disabled` | Someone switched it off. |
| `waiting_for_model` | Its action needs a model and the workspace has none. It runs again once a model is configured. Digests, notifications and connection actions work without one. |
| `paused` | Syna stopped it, with a reason. |

A paused rule shows why, and its owner gets a notification that it stopped. The reasons include:

| Reason | Meaning |
| --- | --- |
| `owner_lost_access` | The owner was removed, suspended, or no longer has the role the rule needs (editor of its project, admin for a workspace-wide rule). |
| `two_step_required` | The workspace requires two-step verification and the owner has not turned it on. See [Two-step verification](../admin/two-step.md). |
| `repeated_failures` | The rule failed 5 times in a row. |
| `block_removed` | The living block it writes was removed from its page. |
| `agent_token_revoked` | The token that wrote it was revoked together with its rules. |
| `database_moved`, `project_merged`, `project_workspace_moved` | A database or a project it depends on was moved: check the rule, then resume it. |

An admin can take over a rule. It then runs with the admin's access, and a rule paused because its owner lost access resumes.

## Limits

Limits keep a rule from running away: each rule runs at most 120 times an hour, a workspace at most 120 times a minute, and rules share a budget of 1,000 model calls a day per workspace, dry runs included. Runs over a rate limit are put back for a few minutes; once the budget is spent, runs that need a model are skipped until midnight UTC. Provider errors are retried with a delay. See [Automation limits](../admin/automation-limits.md) for the details and what counts.

## Try a rule and check what it did

A **dry run** (**Try it** in the rule editor) shows what a rule would write (the summary, the facts, the labels, the recipients, the statements of a living block) without saving anything, also for a rule you have not saved yet. For a rule that acts on items, choose the item to try it on. The model is called and its usage counted. It says so when nothing would change. While you build the conditions, the editor lists the recent items the rule would match, among those both you and the rule's owner can read.

When what a rule read changes while it runs, nothing is written, and the run says so calmly: "What this rule read changed while it ran, so nothing was written."

The **run history** of a rule lists its latest runs, filtered by outcome (done, skipped, failed): what triggered them, how many items they read and wrote, what they skipped and why, the model calls, the cost, and the error of a failed run. It shows counts only, never content, and only runs whose inputs you can read: it can say "No runs you can see yet". Every run is recorded in the audit log.

The overview lists the rules you can see with their last run and failures in the last 24 hours, and, for admins, the model calls and cost of the runs they can see. Schedules are shown in the workspace's time zone.

## Living blocks

A living block is a section of a page that Syna keeps up to date from the memory. You give it an instruction, such as "Open risks for the Dispatch launch" or "What Harbourline asked for this quarter", and Syna writes a few short statements below it, each citing its sources.

### Add a living block

Editors of a page can add a living block to it with an instruction of 3 to 500 characters. The block is created where your cursor is (or at the start of the page) and filled at once. Choose when it refreshes:

- on a schedule: daily at 07:00 by default;
- when the sources change (a memory item trigger);
- only on request.

The block holds up to 8 statements by default. You can limit the projects it looks in.

### The shape of the answer

Syna lays the answer out with the blocks a page has. With **Automatic**, the default, each refresh picks the shape that suits the question. To always get the same one, choose it when you add the block, in the shape menu at the top right of the block, or in its rule:

| Shape | What it is for |
| --- | --- |
| List | Separate points, one per line. |
| Headings | Points grouped by topic. |
| Callouts | A few things nobody should miss: decisions, warnings, notes. |
| Table | Several things compared on the same aspects. |
| To-dos | What someone has to do. One is ticked when a source says it is done, not by hand. |
| Columns | Two or three sides next to each other, such as for and against. |
| Numbers | Figures set large, each with what it measures. |

Choosing a shape writes the block again. In every shape the sources stay next to what they support, and a statement that comes up twice is written once with the sources of both. When the answer does not fit the shape, for example a table with a single column, it is written as a list, and columns with more than three sides as headings. A block that is itself inside a column of the page writes its columns one below the other.

Blocks added before shapes existed are automatic: they keep their list until a refresh picks another shape.

### What a living block can read

A living block uses only content that every reader of the page can read:

- at or below the page's level;
- in the page's project, or in projects open to the whole workspace;
- never content restricted to a private audience.

This scope comes from the page, not from the rule's owner: an admin's living block on a page open to the whole project still uses only what the whole project can read. Within that scope, the owner's own access also applies.

When nothing in that scope answers the instruction, the block says so:

```
Nothing in the sources this block may use answers this yet.
```

### Editing around a living block

The rule rewrites only its own block, and people editing the page see the change live. If nothing changed, nothing is written. The statements inside the block are not edited by hand: to change them, change the question or turn the block into ordinary text.

A block shows its state: being prepared, waiting to be refreshed, ready, empty, or failed (the earlier content stays). When one of its sources leaves the page's scope, or the page is lowered or moved to a wider audience, the block is emptied at once and waits for its refresh; editors see **Refresh**. Revisions of the page never show what a block generated.

To keep what the block says as ordinary text, **detach** it (**Turn into ordinary text** in the block's menu): its content becomes part of the page and the rule stops writing it. Only someone who can read every source of the block can detach it. Deleting the rule detaches its blocks too. Removing the block from the page pauses its rule.

A [public link](../admin/public-links.md) leaves living blocks out of the published page.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /workspaces/{workspace_id}/automation-rules` | Rules you can see, default rules first. |
| `POST /workspaces/{workspace_id}/automation-rules` | Create a rule: `name`, `project_id` (null: workspace-wide), `trigger`, `conditions`, `action`. |
| `POST /automation-rules/{rule_id}/dry-run` | Try a saved rule, optionally on an `item_id`. |
| `POST /workspaces/{workspace_id}/automation-rules/dry-run` | Try a rule that is not saved yet, from its definition. |
| `POST /automation-rules/{rule_id}/run` | Run now. |
| `PATCH /automation-rules/{rule_id}` | Change a rule: the fields you give, each whole. For a living block, `living_block` changes only the `instruction`, `shape`, `project_ids` or `max_statements` given. |
| `GET /automation-rules/{rule_id}/runs` | Run history. |
| `POST /automation-rules/{rule_id}/take-ownership` | An admin takes over a rule. |
| `POST /pages/{page_id}/living-blocks` | Add a living block with an `instruction`, an optional `shape` (`auto`, `list`, `headings`, `callouts`, `table`, `todos`, `columns` or `numbers`) and `trigger`, and `after_block_id` or `at_start`. |
| `POST /pages/{page_id}/living-blocks/{rule_id}/detach` | Detach a living block. |

A schedule trigger looks like this:

```json
{ "type": "schedule", "every": "weekly", "weekday": "monday", "time": "08:00" }
```
