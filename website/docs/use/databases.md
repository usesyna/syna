---
title: Databases
description: Keep structured information in a table of rows with typed properties, look at it through saved views, and move it in and out as CSV.
---

A database is a page that holds rows: customers, incidents, a release plan, the people on a project. Each row has values for the database's properties, and each row is also a page with its own body, so a row about Harbourline can hold the meeting notes about Harbourline.

A database sits in the page tree like any page, or inside a page (see [A database inside a page](#a-database-inside-a-page)). It can also be filled by a connected source (see [Databases that follow a source](#databases-that-follow-a-source)). It has a confidentiality level, a place in the trash, and a mirror in the memory, so search and Ask Syna find its rows. Create one with **New**, then **Database**, beside a project's name, or with **Database – inline** in the `/` menu of a page.

## Who sees which rows

Every row is a page under its database, with its own level. A row can be more confidential than its database, never less. You see the rows you can read and nothing else:

- Views, counts, group totals and filters only ever include the rows you can read.
- A relation cell lists the related rows you can read, with no count of the hidden ones.
- A rollup aggregates only the related rows you can read, and its result does not tell a hidden row from one that does not exist.
- A formula sees the same values as you, so it cannot reveal more than the cells.
- A CSV export holds only the rows you can read.

Two people looking at the same view can therefore see different rows and different totals. Viewers read rows and export them; editors add, change and delete rows, properties, views, calculations and templates. See [Access](../concepts/access.md).

### Show each person only their rows

A project admin can limit every row to the people it names. Open **View settings** above the rows, choose **Who sees the rows**, then **Only the people named in the row**, and pick the person properties that decide (up to 10). Each person then sees the rows that name them in one of those properties and the rows they created. Admins of the project see all of them. **Everyone** opens the rows again.

The limit also covers search, the chat of a row, files uploaded to the row and connected agents. It only narrows: a person still needs access to the project and to the level of the row, and guests are never included.

Limits:

- The database needs at least one `person` property. A property that decides who reads the rows cannot be deleted or changed to another type until you change the setting.
- You cannot limit the rows while some of them hold whiteboards or databases. Move those out of the rows first.
- The setting is changed in the app by a signed-in person, not with an access token. The change is recorded in the audit log.

### Keep a database for some people of the project

A project admin can keep a whole database for some people. Open the database, choose **Share**, then **People**, and under **Who in the project can open it** pick **Only the people I choose**. The admins of the project always read it. For everyone else it disappears with its rows, the pages in them, their chats and their files: from the sidebar, search, Ask Syna, relations and rollups of other databases, notifications and connected agents. **Everyone in the project** opens it again.

If the rows are also limited to the people named in them, both hold: a row is read only by people of the database whom the row names.

Limits:

- You can choose only people who have the project and the clearance for the level of the database.
- People outside the project the database was shared with have to be removed first, and nobody outside can be added while it is kept for some people.
- Its public link is revoked, and its forms take no answers until you open it again. It cannot be moved to another project or duplicated.
- You cannot keep it for some people while its rows hold whiteboards or databases.
- A file that a page outside the database shows too stays with that page. What a synced database copies from a source keeps, in the memory, the readers of the source.
- It is changed in the app by a signed-in person, not with an access token, and it is recorded in the audit log as `database.change_people`.

### Share a database with someone outside the project

Open the database, choose **Share**, then **People**, and pick a person under **Share with one person**. You can choose a member of the workspace who does not have the project, or a [guest](../admin/guests.md#share-a-page-with-a-guest). They find the database under **Shared with you** in the sidebar, to read, or to read and comment.

Admins of the project can do it, and the author of the database if they can edit it. The level of the database and of each row still has to be within the clearance of the person. If the rows are limited to the people named in them, a member sees only the rows that name them or that they created, and a guest sees none of the limited rows.

## Properties

A database has exactly one `title` property, which is the title of each row's page. You add the others:

| Type | Holds |
| --- | --- |
| `text` | Text, up to 10,000 characters. |
| `number` | A number, shown as a plain number, with commas, as a percentage or in a currency (dollar, euro, pound, yen, franc). |
| `select` | One option. |
| `multi_select` | Several options. |
| `status` | One option, each option in a group: `to_do`, `in_progress` or `complete`. You can say [where it can go and who can take it there](status-moves.md). |
| `date` | A day or a time, with an optional end. |
| `place` | A name or an address, with its position on a map. See [Places and maps](#places-and-maps). |
| `checkbox` | True or false. |
| `url`, `email`, `phone` | A link, an address, a number. |
| `person` | People of the workspace, also those [invited who have not joined yet](#assign-to-someone-who-has-not-joined-yet). |
| `files` | Files attached to the row. |
| `relation` | Rows of a database of the workspace. |
| `page` | Standalone pages of the project, picked in each row. |
| `mention` | People, pages, rows, databases and dates, in one cell. See [Mention anything in a column](#mention-anything-in-a-column). |
| `sub_pages` | The pages inside each row. A database has at most one. |
| `button` | A button that runs a rule on the row. See [Rules](rules.md). |
| `rollup` | A value computed over the related rows of a relation. |
| `formula` | A value computed from the other properties of the row. |
| `created_time`, `created_by`, `last_edited_time`, `last_edited_by` | Filled in by Syna. |
| `unique_id` | A number given to each row, with an optional prefix of 1 to 10 letters or digits (`INC-42`). |
| `pull_requests` | The pull requests that name the row. See [Pull requests of a row](#pull-requests-of-a-row). |

When an agent connected with an access token created a row for a person, `created_by` shows the person followed by the agent, for example "Maya Rossi via Claude Code". When an agent made the last change, `last_edited_by` shows it the same way; a later change by hand shows the person alone. The agent is named by its client, else by its token. Rows an agent created before this was recorded show it only when their creation through `create_rows` is still in the audit log.

A number, and a formula or rollup that gives a number, can be drawn as a bar or a ring: edit the property, set **Show as** to **Progress bar** or **Progress ring**, and **Full at** to the number that fills it (100 if you leave it).

Option properties hold up to 200 options, each with a color. Property names have up to 100 characters.

### Assign to someone who has not joined yet

Whoever manages the workspace finds, under the members in a person cell, the group **Invited**: the people with an invitation still valid. They show in grey with their address and **Pending**. Filters, groups, boards and the change of a labels column into a person column take them too.

- **When they join**, everything assigned to them passes to their account, in every database of the workspace, trash included, and in the filters, views, templates and rules that name them. They get one notification that says how many things they have, and find them in **My tasks**. Things in a project or at a level they cannot open are not counted.
- **Until then** an assignment gives no access and sends nothing: no e-mail, no notification, and rules that notify the person skip them. Passing the rows to the account starts no rule and no agent.
- **If the invitation expires** the rows stay assigned and show **Invitation expired**. A new link brings back **Pending**.
- **If the invitation is withdrawn**, Syna asks what becomes of the rows: see [Manage pending invitations](../admin/people.md#manage-pending-invitations).

The address shows only to who manages the workspace. Everyone else reads **Invited person**, and so do exports, formulas, search, public pages and the answers of Ask, whoever asks. Editors can keep or remove an invited person already in a row, but do not find them in the list.

## Mention anything in a column

A **Mentions** property names whatever a row is about, mixed in one cell: the people involved, a contract, a client's row, a whole database, a day. Open the cell and type a name, a title or a date; pages, rows and databases can be in any project of the workspace you can open. They look like the mentions in the text of a page, and a click opens them.

Everyone sees only what they may read. A page you cannot open is left out of the cell, of the filters and of the exports, and nothing says it is there; when you change the cell, it stays for those who can read it. Mentioning a person in a cell does not notify them.

Filter with **contains** and a person, a day or a page; **Me** finds the rows that mention whoever looks at the view. A CSV writes people as `@Name`, days as `2026-03-09` and pages as `Title (id)`, or by the id alone when the title holds a comma, and reads them back the same way; when you write the file by hand, the title alone is enough. A comma always starts the next mention, and a cell with a name nobody can place is counted in the preview. In the API and MCP a cell is a list: the id of a page, a row or a database, `@` followed by the id of a person, or a day.

### Fill a property with AI

A model can write a value from what the row says, for example a one sentence summary or a category. Open the column menu, choose **Fill with AI** (later **AI instructions**) and write what it should put there. Two choices go with it: **Fill the rows that are empty now**, and **Fill new rows by itself, shortly after they are written**. On the page of a row, a button beside the property fills that one cell.

It works for text, number, select, multi-select, status, date, checkbox, URL, email and phone properties. The model reads the values and the text of the row, not the related rows, people or files the cells name. If the row does not say enough, the cell stays empty. You can change any value by hand.

It needs a model set up for the workspace, it makes paid model calls, and it obeys the workspace's external processing ceiling (see [What leaves your instance](../concepts/what-leaves.md)). One request fills up to 500 rows; ask again for the rest. Instructions have up to 2,000 characters. Agents can set the instructions and start a fill through MCP.

### Ask a database in plain words

**Ask**, beside the automations above the rows, opens a panel where you write what you want to know: which suppliers are late, how many tasks each person has, what changed in Milan. The answer links the rows it used, and only the rows you can read count. The rows you selected in the table go with the question, up to 50, so you can write "these".

- **Show rows.** Ask can put a filter, a sort or a grouping in your table. Nobody else sees it and nothing is saved: **Reset** takes it back, **Save for everyone** keeps it. Ask reads the rows as your table shows them, with a filter or a grouping you have not saved. **Show in the table** under an answer puts it there again. To keep it as a tab of its own, ask for a new view.
- **Change rows.** Ask proposes, you decide: a change of one or more rows, new rows, rows to move to the trash or a new view waits in the panel with its values until you choose **Confirm**. **Undo** takes a confirmed change back, unless someone changed those rows or that view since.

What the cells say is read as data: a sentence in a cell never makes Ask do anything. The conversation is saved in Ask with the others.

The button is there when the workspace has a chat model that accepts tools (see [Models and usage](../admin/models-and-usage.md)). The model reads only what the workspace's external processing ceiling allows.

### Pull requests of a row

When a [GitHub connection](../connectors/github.md) brings pull requests into the workspace, a **Pull requests** property shows on each row those that write its ID in the title, the branch or the description: `TASK-12`, also in small letters and inside a branch such as `ada/task-12-login`. Each shows its number, its title and whether it is open, a draft, merged or closed, and opens on GitHub. The database needs an ID property with a prefix; the dialog adds one if there is none.

The property can also move a status or select property: choose it under **Move a column**, then the value **When one opens** and **When one merges**. A row moves once for each pull request that opens (a draft counts) and once when it merges, so you can change the status by hand after. What opened or merged before you chose it moves nothing. The change is made as the person who chose it, and stops when that person can no longer edit the row. A copy of the database, or a project made from a template, shows its pull requests and moves nothing until someone chooses it there.

Each person sees only the pull requests they can read in the workspace's memory. A row moves only for a pull request of its own project, open to everyone in it and at most at the row's level, so that a status never tells of one its readers cannot see. The property cannot be filtered or sorted. Two databases with the same prefix both show a pull request that names both.

### Change a property's type

You can convert a property to another type. Preview the conversion first: Syna tells you how many of your readable rows keep their value and how many lose it. If rows you cannot read would lose their value, the conversion is refused.

### Delete and restore a property

A deleted property can be restored with its values for 30 days. Views that used it keep the reference and work again once it is back. The `title` property cannot be deleted.

## Relations and rollups

A relation links rows of a database to rows of a database in the same workspace, the same one included, up to 500 related rows per cell. A two-way relation also adds the other side to the related database, so a project lists its tasks and each task shows its project. Deleting one side of a two-way relation leaves the other side as a one-way relation.

Turn on **Only one linked row** when a row can have just one, such as the client of an invoice. Cells that already hold more keep them until you change them. On the page of a row, a long list of links is folded: choose **N more** to see all, **Show fewer** to fold it again.

A rollup combines values from readable related rows. Choose **Aggregate…** on a relation column, choose a property and a function, and optionally filter the related rows using their own properties.

- Use `count`, `count_values`, `count_unique`, `count_empty`, `count_not_empty`, `percent_empty`, or `percent_not_empty` to count rows or values.
- Use `sum`, `average`, `median`, `range`, `min`, or `max` for numbers. Dates also support `min`, `max`, `earliest`, `latest`, and `date_range` (text formatted as `earliest -> latest`).
- Use `count_checked`, `count_unchecked`, `percent_checked`, or `percent_unchecked` for checkboxes.
- Use `show_original` or `show_unique` to list values in relation order.

### Map of the databases

**Map of the databases**, in the overview of a project with two or more databases and in the menu of a database, draws them on one canvas: the columns of each, how many rows you can read, and a line for each relation. A relation that goes both ways has an arrow at both ends, and a database of another project shows only its name and its project. Point at a name to follow its lines, and click it to open the database. Databases you can't open are not on the map, and neither are the lines towards them. On a phone the same cards are in a column.

Agents read the same with `map_databases`.

## Formulas

A formula computes a value from the other properties of the row. Refer to a property with `prop("Name")`.

```
if(prop("Status") == "Done", "Shipped " + formatDate(prop("Released"), "D MMMM YYYY"), "Open")
```

- Values are numbers, text in single or double quotes, `true` and `false`, dates and lists.
- Operators: `+ - * / %`, `^` (power), `== != < <= > >=`, `and` (`&&`), `or` (`||`), `not` (`!`). `+` joins text when either side is text.
- Functions: `if`, `and`, `or`, `not`, `concat`, `length`, `contains`, `lower`, `upper`, `replace`, `round`, `floor`, `ceil`, `abs`, `min`, `max`, `now`, `today`, `dateAdd`, `dateBetween`, `formatDate`, `empty`, `toNumber`, `format`.
- Date units for `dateAdd` and `dateBetween`: `years`, `quarters`, `months`, `weeks`, `days`, `hours`, `minutes`, `seconds`.
- Any function can be called on its first argument: `prop("Tags").join(", ")` is `join(prop("Tags"), ", ")`.

### Lists

Relations, multi-selects, people, files and list rollups are lists, and `[1, 2, 3]` writes one. Inside `map`, `filter`, `find`, `some`, `every` and `sort`, `current` is the item and `index` its position, starting from 0. The rows of a relation read as their titles, and `current.prop("Name")` reads a property of a related row.

```
prop("Tasks").filter(current.prop("Done")).map(current.prop("Hours")).sum()
```

- `map(list, value)`, `filter(list, condition)`, `find(list, condition)`, `some(list, condition)`, `every(list, condition)`.
- `sort(list)` or `sort(list, value)` orders from the smallest, empty values last; `reverse(list)` turns it around.
- `first`, `last`, `at(list, position)` (negative positions count from the end), `slice(list, start, end)`.
- `join(list, separator)`, `unique`, `flat`, `length`, `contains`.
- `sum`, `average`, `min`, `max` take lists and single values.

A formula only lists the related rows you can read, like the relation cell itself.

A formula has up to 2,000 characters. A formula that fails, refers to itself in a loop, or does too much work shows an error in its cell instead of failing the whole view.

## Views

A database has saved views. Each view has a layout and its own settings:

| Layout | Shows |
| --- | --- |
| `table` | Rows and columns, with column widths and wrapped cells. |
| `board` | Cards in columns. |
| `list` | One line per row. |
| `calendar` | Rows on the date of a date property. |
| `gallery` | Cards with a cover taken from the row's body or a files property, in small, medium or large. |
| `timeline` | Rows as bars along a date property. |
| `chart` | Totals of the rows drawn as a chart. See [Charts](#charts). |
| `form` | A form that adds rows to the database. See [Forms](#forms). |
| `feed` | Rows one under the other, each with the text of its page. |
| `map` | Rows as pins on a map. See [Places and maps](#places-and-maps). |

Views are the tabs above the rows; **Add a view** starts another view of the same rows. **Filter**, **Sort**, **Group** and **Properties** are above the rows, and **View settings** holds the layout and the options of each layout. A change you make to filters, sorts or grouping is yours alone until you choose **Save for everyone**.

### Filter, sort and group

A filter has up to 50 conditions in groups nested up to 3 levels, and a view has up to 10 sorts. Date conditions can look at a period: this, last or next week, month or year, or the past or next number of days, today included. Filtering or sorting on a formula or rollup works on databases with up to 2,000 rows you can read.

A database can hold a hundred thousand rows and still open, filter and sort without a wait you notice. Rows arrive a page at a time, and the total and the counts of the groups are those of the moment you opened the view.

You can group by a select, multi-select, status, person, relation, checkbox, number, text, date, created time or last edited time property. Dates are grouped by day, week, month or year (**Dates by**). You can reorder and hide groups, and leave out empty ones. A board shows a count in each column, and so does a grouped table in each group.

### Table

- **Freeze columns.** In the column menu, **Freeze up to this column** keeps the columns up to that one in sight while you scroll sideways. **Unfreeze columns** goes back to the title alone.
- **Sub-items.** Turn on **Sub-items** in **View settings** to show rows under their parent. It uses a two-way relation of the database with itself; if there is none, Syna creates **Parent item** and **Sub-items**. **Add a sub-item** adds one under a row.
- **Rows shown.** Tables and lists show 10, 25, 50, 100 or all rows at a time.
- **People at the same table.** A cell someone else is on has a colored outline with their name. Only people who can read the row see it, and it goes away when they leave or do nothing for five minutes. What others change shows while you work: while you write in a cell, values change where they stand, and rows are added, moved or taken away only when you stop.

### Board

A board has one column for each value of the property it is grouped by. Choose **Lanes by** in **View settings** to split the board into horizontal lanes by a second property. Drag a card to another column or lane to change that value of its row.

### Timeline and dependencies

A timeline can show which rows wait for which. Edit a relation of the database with itself, turn on **Rows wait for the ones linked here**, pick the **Date that moves**, and choose what happens when a date changes:

- **Move the rows that would overlap**: a row that would start before the one it waits for ends is moved after it.
- **Move the rows and keep the gap**: waiting rows move by as much as the end of the earlier one moved.
- **Only show arrows**: nothing moves.

The timeline draws the links as arrows. Drag from the handle of one bar to the row that waits for it to add a link. Rows without a date, rows you cannot read and rows that wait for each other in a circle stay where they are. A change that would move more than 200 rows is refused.

### Colors

**Conditional colors**, in **View settings** of a table, list, board or gallery, colors the rows that meet a condition. Color the whole row or the cell of one property. A view has up to 20 rules, and when several match, the first one wins. For people, related rows and pages, a rule can only ask whether the cell is empty.

### Places and maps

In a `place` property, type an address or a name and choose **Find on the map** to pick the right result, or keep the text as written. A `map` view then shows a pin for each row with a position, up to 2,000 rows. **Find them on the map** locates rows that have an address but no position. With more than one place property, pick one under **Place on the map**.

Addresses are looked up only when someone asks. The searched text goes to OpenStreetMap's address service, or to the one the operator set (`SYNA_GEOCODER_URL`), and is not sent for a database above the workspace's external processing ceiling. Map images are loaded by your browser, from OpenStreetMap unless the operator set `SYNA_MAP_TILES_URL`. Leaving either one empty turns that part off. See [What leaves your instance](../concepts/what-leaves.md).

### Lock a view

**Lock view**, in the menu of a view tab, keeps its layout and settings from being changed by mistake. Rows can still be edited, and the view can still be renamed and moved. Anyone can still try a filter or sort for themselves. Choose **Unlock view** to change it. A copy of a locked view starts unlocked.

## Charts

A `chart` view draws the rows of the database as a chart. In the chart settings you choose:

- the type: bar, stacked, line, area, donut or number,
- the X axis (or the slices of a donut): a select, multi-select, status, person, date or relation property. Dates can be grouped by day, week or month,
- for a stacked chart, a second property to split each bar,
- the value: count rows, or count unique values, sum, average, median, minimum or maximum of a number, formula or rollup property,
- for a line or area chart, a running total, with a date axis and a count or a sum,
- for a number chart, a comparison with the previous month by a date property,
- whether to show the values and the legend.

A chart uses the filter of its view, and only counts the rows you can read, like every other view. A row with several options in a multi-select contributes once to each of them, so a count can exceed the number of rows. A chart over more than 20,000 rows asks you to narrow the view with a filter. You can open the rows behind a bar or a slice.

## Forms

A `form` view lets people add rows to the database through a form instead of the table. A form is write-only: a person who fills it in does not see the rows.

In the form settings you choose which properties appear as fields, in what order, and for each its label, help text and whether it is required. You can hide a field and give it a fixed value, or a default value. A field for a select, multi-select or status property can offer only some of the options.

A field can appear only after a certain answer. Set **Show this field** to **When the answer is** and pick the values. The answer it depends on must be a select, multi-select, status or checkbox field placed earlier in the form. A field that is not shown is left empty. You also write a description, a confirmation message or a redirect address (`http` or `https`), and choose people to notify. Only people who can read the new row receive a notification.

A form can be filled in two ways:

- **Internal form link.** Project members submit from inside Syna. This is off by default. To open the internal link, turn on **Let project members submit, including members who cannot read the database** and **Accept responses**. It then works for members who can read the database and for those who cannot. People fields appear only on the internal form.
- **Public form link.** Anyone with the link can fill in the form, with no account. Only text, number, date, select, multi-select, status, checkbox, URL and email fields can be public, plus the title.

Publishing a public form follows the same rules as a [public link](../admin/public-links.md): the instance and the workspace must allow it, and you need the role the workspace asks for. Syna shows a preview of exactly what visitors will see, which you confirm. The address looks like `<your Syna address>/share/form/<token>`, and anyone who has it can submit, so treat it as a secret. **Revoke public link** stops it, and turning off **Accept responses** closes both links. If the form changes after you confirmed it, the public link waits until you confirm it again. A submission becomes a new row at the confidentiality level of the database, marked as submitted through a public form. Each form accepts at most 60 public submissions a minute.

## Calculations

**Calculations**, under the columns of a table, computes one value per column over the rows the view shows you; on a board, **Calculate over the cards** does the same in each column. Choose a function per property:

| Property | Functions |
| --- | --- |
| Any | Count, With value, Unique, Empty, % empty, % filled |
| Number, unique id | Sum, Average, Median, Min, Max, Range |
| Date, created time, last edited time | Earliest, Latest, Range (in days) |

Formulas and rollups take any of them; one that does not fit their values shows no value. A calculation is saved with the view, and in a grouped view it is shown for each group too.

Calculations only count the rows and values you can read, like everything else in a view. When a view matches more than 20,000 rows, or its formulas and rollups would take too much work, a calculation says "Too many rows or values to compute this here" rather than show a partial number: narrow the view with a filter.

## Rows and templates

Add rows one at a time, duplicate a row, or change or delete up to 500 rows at once. A deleted row goes to the trash like a page and can be restored for 30 days. If you try to close the tab while changes to rows are still being saved, the browser asks first.

### Row templates

A template is a starting point for new rows: a name, a title, an icon, property values and a body. **Manage templates**, in the menu beside **New**, creates and edits them; **New from a template** creates a row with all of them filled in. A template shows you only the linked rows and files you can read.

To make a template from a page you already wrote, open the menu of the row and choose **Save as template**. New rows then start with a copy of its blocks and embedded views. The title and values of the row are not kept: set them in **Manage templates**. To change the text of such a template, save a row as a template again.

A view can have a default template: choose it under **New rows start from** in **View settings**. A button in a page can also add a row from a template (see [Pages](pages.md)).

### Rows that come back

For a weekly review or a monthly check, open **Automations** on the database and choose **Recurring row**. Pick every day or a day of the week, a time (in the workspace's time zone), a template or a title, and, if you like, a date property that gets today's date. It is a rule like any other: see [Rules](rules.md).

### Close a sprint

When rows of another database link to a row, such as the tasks of a sprint, and those tasks have a status, the menu of the row offers **Close and move to the next**. It moves the open tasks to the row you choose, or to a new one, and marks the closed row complete if it has a status. A new one takes the next number in the title (`Sprint 12` becomes `Sprint 13`), its date ranges start right after those of the closed one, and it is set to in progress. Finished tasks stay where they are. At most 500 open tasks move at a time.

### Merge duplicate rows

In a table, select from 2 to 21 rows and choose **Merge**, then pick the row to keep. It keeps its own values and takes the ones it lacks from the others. Lists such as links, people, files and options are joined, the text of the other pages is added to its page, and relations from other databases that you can edit point to it. The other rows go to the trash for 30 days. The merge is refused if another row is more confidential than the one you keep, or is read by different people. Agents can merge rows through MCP, which leaves the text of the pages to them.

## The page of a row

### Where the properties show

The properties of a row can sit **Above the text**, **In a side panel** or **In a separate tab**. You can choose this at five levels, and the nearest choice wins:

| For | Where to choose |
| --- | --- |
| One page | The **…** menu of the page, **Properties**. |
| One database | **View settings**, **Properties on the page of a row**. |
| One project | **Project settings**, **Where the fields of a row go** under **Advanced**. |
| One workspace | **Settings, General**, **Where the fields of a row go** under **Advanced**. |
| The whole server | **Settings, Appearance**, **Where the fields of a row go** under **Advanced**, for whoever runs the server. |

Where there is no room for a side panel, the properties show above the text.

To decide how one property shows, choose its name on the page of a row. **Highlighted under the title**, **Always shown**, **Hidden when empty**, **Always hidden** or **Automatic**, which folds empty properties away when there are many. Folded properties stay one click away. This applies to every row of the database.

### Chat of a row

**Chat**, at the top of a row, opens a conversation about it beside the page. It starts with the first message, and whoever can open the row can read and write in it. The same conversation is in Messages. See [Conversations](conversations.md).

## Rows from conversations

- **From a message.** Choose **Create a task or decision…** on a message, then the database and the title, and fill in the offered fields. The new page quotes the message and links back to it, and the message shows the row to those who can read it. See [Conversations](conversations.md).
- **Calls.** To keep a register of calls, pick a database in **Settings, Chat and calls**, **Record calls in** under **Advanced**: see [Calls](../admin/calls.md#keep-a-register-of-calls). Each call started in a public channel adds a row with its date, and links it to the row the chat belongs to when there is a matching relation. Direct conversations and private channels are never registered, and the person who starts the call must be able to edit the database.

## Databases that follow a source

A database can take its rows from a [connected source](../connectors/index.md): the issues of GitHub, Jira, Linear or YouTrack, the files of Google Drive, the events of a calendar, or what another connection imports into the project.

Start a new database and choose **From a source**, pick the **Source** and, under **What becomes a row**, the kinds of items, then **Create synced database**. The rows arrive shortly after and follow the source each time it syncs. The line above the rows says what it follows and when it was updated.

- Columns filled by the source are read only, and you cannot add rows by hand. Add columns of your own next to them: a sync never changes them.
- An item that goes away takes its row to the trash.
- Only items open to the whole project and not above the database's level become rows. The database says how many stay out because of their level.
- A database keeps the latest 5,000 items.
- The sync works with the access of the person who set it up. It pauses if that person can no longer edit the database, if the database moves to another project or if the source is removed.

**Stop syncing** leaves the rows as ordinary rows that you can change. You cannot start it again on the same database. Agents can create and stop these databases through MCP.

## Import and export CSV

**Export** writes the rows you can read as CSV, one column per property, filtered and ordered like a view if you choose one. An export holds at most 20,000 rows: filter the view first if you have more.

**Import CSV** creates rows from a CSV file with a header row, up to 5 MB, 5,000 rows and 100 columns. Each column matches a property by name, or one you choose, or is skipped; columns that match nothing can become new text properties. An import is a dry run by default: it reports how each column maps and how many cells cannot be read as the property's type, and writes nothing. In the app, the dialog shows that mapping, lets you change it, and then imports them with **Import N rows**. Imported rows reach search and Ask Syna a few minutes later, while they are indexed.

A CSV exported from Syna imports back. To take a copy of a whole workspace or project, with every database as Markdown and CSV, see [Exports](exports.md).

## A database inside a page

A page can show a database in two ways, both from its `/` menu:

- **Database – inline** creates a new database inside the page, shown as a table. It is a database like any other, nested under the page.
- **Linked view of a database…** shows a view of a database kept elsewhere: pick the database, then the view, or start a new table view.

Either way the rows stay in the database: the page only holds its id and the view's, so nothing of the rows is copied into the page, its search entry or a public link. Readers see the rows they can read, and a reader who cannot open the database sees "Restricted". A linked view of one of the database's views is the same view as on the database's own page, so changing its filters or columns changes it everywhere it appears. When you add it you can instead start a view that belongs to this page only: changes to it show nowhere else. A block that shows a chosen view of a database kept elsewhere has no view tabs. **Open as full page** opens the database itself.

### Show what relates to the page

A filter can follow the page the view is in. In a condition on a relation, choose **This page** as the value: put the view in the page of a client, for example, and it lists the rows of that client only. It also works on a rollup that shows the values of a relation of the related rows, such as the client of the job a decision belongs to. A new row added from the view is linked to the page. Where the page is not a matching row, the view stays empty and says why.

With a row template that holds such a view, every new row shows what is related to it.

### Build a dashboard

A dashboard is an ordinary page that puts numbers, charts and views of several databases side by side. Type `/dashboard` to start one: a filter, three places above and two below. Click a place, pick a database, then one of its views or a **New number**, **New chart** or **New view** that belongs to this page. You can move, add and remove the places like any other block in columns, and write text around them.

The filter holds dates and a person, and applies to every database view in the page. You can also add it alone to an existing page, with **Filter for the databases here** in the `/` menu. In each database it looks at:

- the date the chart, calendar or timeline is drawn on, else the first date property, else the creation time if the database shows it as a property,
- the first person property, else **Created by**.

A line above each view says which properties it follows, or that the filter does not apply because the database has nothing that fits. The filter adds to the filter of the view and never changes it. What you choose is only for you, until someone who can edit the page chooses **Save for everyone**. When a page has more than one filter, the first counts.

Numbers and charts count only the rows each reader can open, so two people can see different totals on the same dashboard. A [public link](pages.md) does not show the filter and does not apply it.

An agent can write the same page: `:::database-filter dates=this_month person=me` followed by columns that hold the views it made for the page.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `POST /projects/{project_id}/databases` | Create a database with its properties. |
| `POST /databases/{database_id}/query` | Run a view, or a filter and sorts, page by page. `GET` works too, for read-only tokens. |
| `POST /databases/{database_id}/rows` | Add a row, optionally from a `template_id`. |
| `PATCH /database-rows/{row_id}` | Change values, title or icon of a row. |
| `POST /databases/{database_id}/formula/check` | Check a formula before saving it. |
| `POST /databases/{database_id}/properties/{property_id}/convert` | Change a property's type; `dry_run` previews it. |
| `GET /databases/{database_id}/export` | CSV of the rows the caller can read; `view_id` applies a view. |
| `POST /databases/{database_id}/import` | Import CSV text; `dry_run` is `true` unless you set it to `false`. |
