---
title: Set up agents
nav: Agents
description: Create agents that work by themselves in a workspace, decide what they read and where they write, limit what they cost, and stop them.
---

Agents are members of a workspace that work by themselves. This page is for who sets them up: owners and admins, and the people [the workspace lets](who-can-do-what.md#what-each-person-can-do), each for their own. For what people see, see [Agents](../use/agents.md).

Agents need a language model that can use tools: see [Model providers](../operate/model-providers.md). Without any, the page **Agents** tells admins what is missing and nobody else sees it.

## Create one

Open **Settings**, your workspace, then **Agents**. Start from a ready example with **Use**, or choose **New agent**. An agent starts turned off and writes nowhere. Set it up on its page, then turn it on.

| Example        | What it does                                             | Before you turn it on                                                                 |
| -------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Weekly summary | Every Friday, a page with what changed in the week.      | Allow it to write in the project.                                                     |
| Late tasks     | Every morning, a message with the tasks past their date. | Allow it to write in the project, and add it to a channel.                            |
| Page keeper    | Every Monday, corrects one page.                         | Paste the link of the page in **What it does**, and allow it to write in the project. |

The instructions of an example, and what the agent says when it cannot answer, are in the language of who creates it. You can rewrite the instructions in any language.

## What it reaches

- **Reads**: the projects it may read. It reaches no private page and no direct conversation.
- **Writes by itself**: among those, the projects where it changes pages and rows and posts without asking. None at first. Anywhere else it proposes, and the person it works for decides in Ask. It also proposes on pages and databases that are public on the web, with a link or in a published site, or given to single people, and when a relation would change a row outside these projects.
- **Up to the level**: it reads and writes nothing above this level. A new agent takes the usual level of its projects, never above your own.
- **What it uses**: pages, databases, whiteboards, channels, and whether it may write pages, write rows or post. With channels it reads the public ones of its projects, and the private ones it was added to.

To let it post or answer in a channel, add it to the channel as you add a [bot](bots-and-webhooks.md).

## Who it works for

An agent has no access of its own. It works with the access of one person, narrowed by what you chose above: the one who last saved it. Whoever saves it takes that place, so nobody can make an agent do what they could not do themselves. Turning it on takes that place only when the person can no longer have agents. If you save an agent that reads a project you cannot open, it loses that project.

Access is checked at every step. When somebody else asks the agent for something, it reads only what both can read. When that person can no longer create agents, because the workspace stopped letting them or they left the group that lets them, the agent pauses until somebody who can turns it on. Who has the duty **AI and costs** sees what each agent costs, sets its monthly limit and turns it off, and does not read its instructions.

## Agents of people who are not admins

At first only admins create agents. To let others, open **Settings**, **What each person can do**, then **Create agents**. Their agents have the same rules as any other, and these:

- They read and write only in the projects where that person can write. A project the person only reads is out of reach.
- When the person loses the permission, a project or the workspace, the agent stops at the next step, also in the middle of a run.
- All the agents of one person share a monthly limit, on top of the budget of each. It is 5 US dollars at first; admins change it under **Agents**, **Monthly limit for each person's agents**. With 0 only the agents of admins work. Deleting an agent does not give its cost back.
- One person can have up to 10.
- They use only the models an admin set up for the workspace.

If your workspace already lets people who are not admins create agents, these rules also apply to the agents they have, from the update on:

- An agent stops reading the projects where its person only reads. If none is left, it pauses.
- The monthly limit counts what their agents already spent this month. At the limit they stop until the next month, or until an admin raises it.
- The agents of people from outside the company pause.
- Who has more than 10 keeps them, and cannot create others.

Admins see every agent, what it costs and how its runs ended. What a run read and wrote is shown to an admin only when they can open all of it. An agent that an admin, or who has the duty **AI and costs**, turned off can be turned on again only by an admin.

## Which model it uses

Under **Limits**, **Model** says which of the two language models of the workspace the agent works with:

- **The usual one**: the model that answers in Ask. This is what a new agent uses.
- **The smaller one**: the model of the automatic jobs. It usually costs much less, and is enough for simple, repeated work such as a list of late tasks. It can miss more in long or delicate work: read the log after you switch.

Each choice shows the name of its model and, when both list prices are known, how they compare for the same amount of text. A smaller model may take more steps to finish, so the saving on a run can be less than that. The models themselves are set in **AI and usage**.

The agent does everything with the model you chose, also the check at the end of a run. A larger model could check better, but it would cost more than you decided. The budget is counted at the price of that model.

If the model is removed, or replaced with one that cannot use tools, the agent does not move to the other one, which may cost more. It stops, says so to whoever mentions it, and its page tells you what to do.

## When it starts

- **On a schedule**: every day, week or month, at a time in a time zone.
- **After something happens**: a page changes, a row is added or changes in a database, or something is added to the memory of a project. It waits two minutes, so that several changes start it once. A change made from [another server](other-servers.md) starts rules, not agents.
- **When mentioned**: people start it with `@` in its channels and in the comments of its projects. Turning it on lets it read channels too.
- **Start now**, on its page, whenever you want.

An agent does one run at a time. What an agent writes never starts an agent or a [rule](../use/rules.md). A rule that runs on a date does not send a row to a webhook or by mail when an agent was the last to change it. It does when a person changed the row after the agent, before that date. Messages in channels and what a rule wrote in a connected source do not count as new memory.

## Limits

| Limit                            | Value                                                                                |
| -------------------------------- | ------------------------------------------------------------------------------------ |
| Monthly budget                   | You choose it, in US dollars. The month is the calendar month in UTC.                |
| Changes and proposals in one run | You choose it, up to 50. Each row counts as one, also the rows a date moves with it. |
| Time of one run                  | 10 minutes                                                                           |
| Steps of one run                 | 16 turns with the model and 30 uses of its tools                                     |
| Agents of one person, together   | 5 US dollars a month unless an admin changes it. Not for the agents of admins.       |
| Runs of one agent                | 12 per hour                                                                          |
| Runs in one workspace            | 60 per hour                                                                          |
| Mentions by one person           | 6 in 10 minutes                                                                      |

At a limit the agent stops, keeps what it did until then, and says in its log which limit it was. When a person asked, it tells them too.

A change that would go over the number, or end after the time, is refused as a whole.

The budget is checked before each call to the model, for the most that call could cost. If the model does not say what a call used, that most is what counts. Costs are estimates from the list prices. A model without a known price is counted at the dearest price on the list, so the budget ends early rather than late.

## What it reads is never an order

Pages, messages, rows and imported items can contain text that asks for something, written by mistake or on purpose. An agent treats all of it as material to read. This is not left to the model alone: whatever a text asks, the agent still has only the projects, the level and the tools you chose, still cannot delete for good or touch people, access and settings, and cannot write something where more people would read it than its sources.

A model can still be misled inside those bounds, for example into writing a wrong sentence. Give each agent only what it needs, and read its log in the first weeks.

## Stop an agent

- **Stop** ends the run in progress. What it had already written stays, and can be undone from the log.
- The switch on its page turns it off, and stops a run in progress at once.
- **Delete the agent** removes it with its log and takes it out of its channels. What it wrote stays. Its account cannot be used again, not even as a bot. During a [legal hold](message-retention.md#legal-hold) an agent can only be turned off.
- Who runs the server can stop every agent of every workspace: **Administration**, **AI and agents**, **Agents of the workspaces**.

What agents change is also in the [audit log](audit.md), with the agent, its run and the person behind it.
