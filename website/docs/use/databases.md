---
title: Databases
description: Keep structured information in a table of rows with typed properties, look at it through saved views, and move it in and out as CSV.
---

A database is a page that holds rows: customers, incidents, a release plan, the people on a project. Each row has values for the database's properties, and each row is also a page with its own body, so a row about Harbourline can hold the meeting notes about Harbourline.

A database sits in the page tree like any page, or inside a page (see [A database inside a page](#a-database-inside-a-page)). It has a confidentiality level, a place in the trash, and a mirror in the memory, so search and Ask Syna find its rows. Create one with **New database** on a project's **Overview** tab, or with **Database – inline** in the `/` menu of a page.

## Who sees which rows

Every row is a page under its database, with its own level. A row can be more confidential than its database, never less. You see the rows you can read and nothing else:

- Views, counts, group totals and filters only ever include the rows you can read.
- A relation cell lists the related rows you can read, with no count of the hidden ones.
- A rollup aggregates only the related rows you can read, and its result does not tell a hidden row from one that does not exist.
- A formula sees the same values as you, so it cannot reveal more than the cells.
- A CSV export holds only the rows you can read.

Two people looking at the same view can therefore see different rows and different totals. Viewers read rows and export them; editors add, change and delete rows, properties, views, calculations and templates. See [Access](../concepts/access.md).

## Properties

A database has exactly one `title` property, which is the title of each row's page. You add the others:

| Type | Holds |
| --- | --- |
| `text` | Text, up to 10,000 characters. |
| `number` | A number, shown as a plain number, with commas, as a percentage or in a currency (dollar, euro, pound, yen, franc). |
| `select` | One option. |
| `multi_select` | Several options. |
| `status` | One option, each option in a group: `to_do`, `in_progress` or `complete`. |
| `date` | A day or a time, with an optional end. |
| `checkbox` | True or false. |
| `url`, `email`, `phone` | A link, an address, a number. |
| `person` | People of the workspace. |
| `files` | Files attached to the row. |
| `relation` | Rows of another database of the workspace. |
| `rollup` | A value computed over the related rows of a relation. |
| `formula` | A value computed from the other properties of the row. |
| `created_time`, `created_by`, `last_edited_time`, `last_edited_by` | Filled in by Syna. |
| `unique_id` | A number given to each row, with an optional prefix of 1 to 10 letters or digits (`INC-42`). |

When an agent connected with an access token created a row for a person, `created_by` shows the person followed by the agent, for example "Maya Rossi via Claude Code". When an agent made the last change, `last_edited_by` shows it the same way; a later change by hand shows the person alone. The agent is named by its client, else by its token. Rows an agent created before this was recorded show it only when their creation through `create_rows` is still in the audit log.

Option properties hold up to 200 options, each with a color. Property names have up to 100 characters.

### Change a property's type

You can convert a property to another type. Preview the conversion first: Syna tells you how many of your readable rows keep their value and how many lose it. If rows you cannot read would lose their value, the conversion is refused.

### Delete and restore a property

A deleted property can be restored with its values for 30 days. Views that used it keep the reference and work again once it is back. The `title` property cannot be deleted.

## Relations and rollups

A relation links rows of one database to rows of another database in the same workspace, up to 500 related rows per cell. A two-way relation also adds the other side to the related database, so a project lists its tasks and each task shows its project. Deleting one side of a two-way relation leaves the other side as a one-way relation.

A rollup combines values from readable related rows. Choose **Aggregate…** on a relation column, choose a property and a function, and optionally filter the related rows using their own properties.

- Use `count`, `count_values`, `count_unique`, `count_empty`, `count_not_empty`, `percent_empty`, or `percent_not_empty` to count rows or values.
- Use `sum`, `average`, `median`, `range`, `min`, or `max` for numbers. Dates also support `min`, `max`, `earliest`, `latest`, and `date_range` (text formatted as `earliest -> latest`).
- Use `count_checked`, `count_unchecked`, `percent_checked`, or `percent_unchecked` for checkboxes.
- Use `show_original` or `show_unique` to list values in relation order.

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
| `board` | Cards in columns, grouped by a select, multi-select, status or person property. |
| `list` | One line per row. |
| `calendar` | Rows on the date of a date property. |
| `gallery` | Cards with a cover taken from the row's body or a files property, in small, medium or large. |
| `timeline` | Rows along a date property. |
| `chart` | Totals of the rows drawn as a chart. See [Charts](#charts). |
| `form` | A form that adds rows to the database. See [Forms](#forms). |

Views are the tabs above the rows; **Add a view** starts another view of the same rows. Every view can choose its visible properties (**Properties**), filter rows (**Filter**), sort them (**Sort**), and group them (**Group by** a select, status or person property, with the order of the groups, hidden groups and empty groups left out). A board shows a count in each column, and so does a grouped table in each group.

A filter has up to 50 conditions in groups nested up to 3 levels, and a view has up to 10 sorts. Filtering or sorting on a formula or rollup works on databases with up to 2,000 rows you can read.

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

In the form settings you choose which properties appear as fields, in what order, and for each its label, help text and whether it is required. You can hide a field and give it a fixed value, or a default value. A field for a select, multi-select or status property can offer only some of the options. You also write a description, a confirmation message or a redirect address (`http` or `https`), and choose people to notify. Only people who can read the new row receive a notification.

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

Add rows one at a time, duplicate a row, or change or delete up to 500 rows at once. A deleted row goes to the trash like a page and can be restored for 30 days.

A template is a starting point for new rows: a name, a title, an icon, property values and a body. **Manage templates**, in the menu beside **New**, creates and edits them; **New from a template** creates a row with all of them filled in. A template shows you only the linked rows and files you can read.

## Import and export CSV

**Export** writes the rows you can read as CSV, one column per property, filtered and ordered like a view if you choose one. An export holds at most 20,000 rows: filter the view first if you have more.

**Import CSV** creates rows from a CSV file with a header row, up to 5 MB, 5,000 rows and 100 columns. Each column matches a property by name, or one you choose, or is skipped; columns that match nothing can become new text properties. An import is a dry run by default: it reports how each column maps and how many cells cannot be read as the property's type, and writes nothing. In the app, the dialog shows that mapping, lets you change it, and then imports them with **Import N rows**. Imported rows reach search and Ask Syna a few minutes later, while they are indexed.

A CSV exported from Syna imports back. To take a copy of a whole workspace or project, with every database as Markdown and CSV, see [Exports](exports.md).

## A database inside a page

A page can show a database in two ways, both from its `/` menu:

- **Database – inline** creates a new database inside the page, shown as a table. It is a database like any other, nested under the page.
- **Linked view of a database…** shows a view of a database kept elsewhere: pick the database, then the view, or start a new table view.

Either way the rows stay in the database: the page only holds its id and the view's, so nothing of the rows is copied into the page, its search entry or a public link. Readers see the rows they can read, and a reader who cannot open the database sees "Restricted". A linked view shows the same view as the database's own page, so changing its filters or columns changes it everywhere it appears; **Open as full page** opens the database itself.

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
