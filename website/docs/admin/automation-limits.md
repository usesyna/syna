---
title: Automation limits
description: The limits that keep rules and living blocks from running away, what counts against them, what people see when a rule waits, and where the numbers come from.
---

Rules and living blocks run on their own, so Syna puts fixed limits around them. They protect two things: the server, from a rule that fires on every change, and your model bill, from a rule that calls the model far more than anyone expected. This page is for the owners and admins who watch over automations. For writing rules, see [Rules](../use/rules.md).

## The limits

| Limit | Value | What happens when it is reached |
| --- | --- | --- |
| Runs of one rule | 120 per hour | The run is put back and tried again 5 minutes later. |
| Runs in one workspace | 120 per minute, all rules together | The same: put back for 5 minutes. |
| Model calls for automations | 1,000 per workspace per day | Runs that need a model are skipped until the day ends. |
| Dry runs in one workspace | 30 per minute | **Try it** is refused and says how many seconds to wait. |
| Dry runs of one saved rule | 60 per hour | The same. |
| Dry runs of rules not saved yet | 60 per hour per person | The same. |

The day of the model budget is the calendar day in UTC: it starts again at midnight UTC, whatever the workspace's time zone. The hour and minute limits count the last hour or minute, as a sliding window for runs and in fixed windows for dry runs.

A run that was put back keeps its place: nothing is lost, it simply happens later. A run skipped for the budget is recorded with the reason and is not tried again by itself.

## Large imports

Connecting a source can bring in thousands of files at once. Rules that call the model for each new item, such as summaries, facts and labels, would spend the budget of the day on them in minutes, and the items after that would be skipped for good. So Syna spreads them:

- **The first import of a connection, or a full one:** each rule works on 100 imported items a day, spread over the day, until it has seen them all.
- **A later sync that brings many items:** each rule works on the first 50 at once and on the others at 100 a day.
- **Rules that rewrite a page** when something arrives do it at most once an hour while a large import goes on.
- **Agents** that start when an item is added do not start for the items of a large import.

What is imported can be searched and used by Ask straight away. Only the summaries, facts and labels come later. Ten thousand files take about a hundred days: turn a rule off, or narrow it to a project, if you do not need it on everything.

## What counts as a model call

Every call a rule makes to the automations model counts once against the daily budget: one summary, one fact extraction, one classification, one digest written by the model, one refresh of a living block. A rule that acts on twenty items in one run makes up to twenty calls.

- **Dry runs count.** **Try it** calls the model for real, and its call counts against the same budget as real runs. The editor says so under the button.
- **A call given back does not count.** When the provider refuses or fails before answering, or when the sources changed just before the call and nothing was sent, the call is returned to the budget.
- **Actions without a model never count**: notifications, connection actions, and digests while no model is set up (they then list what changed instead of writing about it).
- **Ask Syna and @Syna are separate.** Questions to the assistant have their own limits and do not use the automations budget.

## What people see

- **Rules waiting for a model.** While the workspace has no automations model, rules that summarise, extract facts, label or keep living blocks show **Waiting for a model**, and the Automations tab says once that they are waiting. Nothing is recorded and nothing is lost: they start again once a model is set up in **Settings, AI and usage**, then **Model for automatic jobs** under **Advanced**.
- **A spent budget.** The run history of each affected rule shows a skipped run with "The daily budget of model calls is used up".
- **Rate limits** are invisible: the run starts a few minutes later than usual.
- **The overview.** On the **Automations** tab, owners and admins see **Model calls** in the last 24 hours next to the daily budget ("of 1,000 a day") and the approximate cost. It adds up the runs you can see in the last 24 hours, without dry runs, so it is a guide rather than the exact count the budget uses.

## Changing the numbers

These limits are fixed in the code of this version: there is no setting, environment variable or screen that changes them. If they do not fit your use, keep rules narrow with conditions (a project, a source type, a minimum length), prefer schedules to triggers on every change for heavy work, and turn off the default rules you do not need.

To cap what a model may read rather than how often it is called, use the external processing ceiling, **What AI can read** in **Settings, AI and usage**: see [Models and usage](models-and-usage.md). To see what automations cost, open **What it costs** on the same page: **By what** shows them next to the other uses, and **By person** counts them as **Automatic jobs**.
