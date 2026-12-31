---
title: Allowed moves of a status
nav: Allowed moves
description: Decide where a status can go from each step, who can take it there and what has to be filled in first, for people, agents and automations alike.
---

A [status property](databases.md#properties) normally goes from any option to any other. That is fine for a small team that knows how it works. When a step matters, for instance because somebody has to check the work before it is done, you can say which changes are allowed. Syna calls each one a **move**: from one status to another, by whom, and with what filled in.

An example with four statuses, for a team that reviews its work:

| Move | From | To | Who can make it | Filled in first |
| --- | --- | --- | --- | --- |
| Start | To do | In progress | Everyone who edits the row | |
| Send to review | In progress | In review | Who is in **Assignee** | **Notes** |
| Approve | In review | Done | The group Quality | |
| Send back | In review | In progress | The group Quality | **Notes** |

With these four, nobody goes from **To do** to **Done** in one step, and nobody approves work without being in the group.

## Who can set them

Only the admins of the project. Once a status has moves, only admins change its settings and its type, or delete it. Everyone else who opens the table can read the moves: in the menu of the column, choose **See the allowed moves**.

An admin is not above the moves. If an admin should be able to skip a step, add a move for the admins.

## Set the moves

1. Open the database as a table and open the menu of the status column.
2. Choose **Allowed moves…**.
3. Choose **Follow the order of the options** to start with a move for new rows and one from each option to the next, or **Add a move** to start from nothing.
4. Open a move to change it, then **Save the moves**.

**Follow the order of the options** only leads forward. If work can go back, add the moves that take it back.

A move has:

| Field | What it says |
| --- | --- |
| **Name of the move** | What people read when they choose it, such as "Send to review". |
| **From** | The statuses it starts from. Leave **Any status** for all of them. **A new row** says where new rows start. |
| **To** | The status it leads to. |
| **Who can make it** | People, groups, the admins of the project, who created the row, or who is in a person property such as **Assignee**. One of them is enough. Leave it empty for everyone who edits the row. |
| **Filled in first** | Properties that cannot be empty. A checkbox has to be ticked. |
| **Writes by itself** | Values Syna writes with the change, such as the day in **Closed on**, or who made the move in **Reviewer**. |
| **For which rows** | Only the rows with a certain option in another property, such as those where **Type** is **Bug**. |

To go back to a status that goes anywhere, remove every move and save.

## Where new rows start

A new row starts in the default option of the status, as always. A move from **A new row** takes its place. If that move asks for something that is not there yet, the row is created without a status, and gets one when somebody fills it in and makes the move.

## Different moves for different rows

With **For which rows** a bug and a task in the same database can follow different steps. A row that no move is about is not limited: it goes anywhere. If a row changes type and its status is not one of the steps of the new type, it starts again from the first one.

## What people see

When you open the status of a row, you find only the options a move leads to, each with the name of the move. If one is not possible for you now, it is there with the reason below it:

- **Fill in Notes first**: something is missing. Fill it in, then choose the status again.
- **Only for the group Quality**: the move is for other people.

If no move leads out of there, the list says so.

On a [board](databases.md#board) grouped by the status, a card dropped where it cannot go stays where it was, and a message says why. With many rows selected, Syna says how many of them can go to each status. Those move, and the others stay.

A status with moves cannot be emptied, in the rows they are about.

Nobody can put their own name in **Assignee** and make the move meant for the assignee in the same change: first the name, then the move.

## Agents, automations, forms and files

The moves hold for everything that changes a row, not only for people in the app:

- **Agents** are refused like people. An agent moves a row for the person who asked, and never as an admin.
- **Automations** make the move as the person they run for. One that tries a change that is not allowed stops there, and the run says that the rules of the status do not allow it.
- **Forms** cannot start a row in a status where no move lets it start.
- **A CSV file** is refused when one of its rows cannot start in the status it has there.
- **Undo** is a change too: it works only if a move leads back.

## When something changes later

- **An option is removed**: the moves that lead to it, or start only from it, go away with it. Syna says how many before you save.
- **A property that a move names** cannot be deleted or changed in type until you take it out of the move.
- **A project made from a template** keeps the moves. Those meant for certain people or groups become moves for the admins of the new project, because the people may be others there.
- **A database that [follows a source](databases.md#databases-that-follow-a-source)** has no moves on the status that comes from the source: the source decides.

## Moves that come from Jira

When you [bring in a Jira Data Center](../admin/atlassian-data-center.md), the workflow of each project becomes the moves of its status, with the names its transitions had. You can change them like any other. The report of the import names what a transition checked and Syna does not know: look at those first, because that check is gone.
