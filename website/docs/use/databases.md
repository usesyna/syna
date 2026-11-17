---
title: Databases
description: Keep structured information in a table of rows with typed properties, look at it through saved views, and move it in and out as CSV.
---

A database is a page that holds rows: customers, incidents, a release plan, the people on a project. Each row has values for the database's properties, and each row is also a page with its own body, so a row about Harbourline can hold the meeting notes about Harbourline.

A database sits in the page tree like any page. It has a confidentiality level, a place in the trash, and a mirror in the memory, so search and Ask Syna find its rows.

## Who sees which rows

Every row is a page under its database, with its own level. A row can be more confidential than its database, never less. You see the rows you can read and nothing else:

- Views, counts, group totals and filters only ever include the rows you can read.
- A relation cell lists the related rows you can read, with no count of the hidden ones.
- A rollup aggregates only the related rows you can read, and its result does not tell a hidden row from one that does not exist.
- A formula sees the same values as you, so it cannot reveal more than the cells.
- A CSV export holds only the rows you can read.

Two people looking at the same view can therefore see different rows and different totals. Viewers read rows and export them; editors add, change and delete rows, properties, views and templates. See [Access](../concepts/access.md).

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

Option properties hold up to 200 options, each with a color. Property names have up to 100 characters.

### Change a property's type

You can convert a property to another type. Preview the conversion first: Syna tells you how many of your readable rows keep their value and how many lose it. If rows you cannot read would lose their value, the conversion is refused.

### Delete and restore a property

A deleted property can be restored with its values for 30 days. Views that used it keep the reference and work again once it is back. The `title` property cannot be deleted.

## Relations and rollups

A relation links rows of one database to rows of another database in the same workspace, up to 500 related rows per cell. A two-way relation also adds the other side to the related database, so a project lists its tasks and each task shows its project. Deleting one side of a two-way relation leaves the other side as a one-way relation.

A rollup reads a property of the related rows and combines it with one of these functions: `count`, `count_values`, `count_unique`, `sum`, `average`, `min`, `max`, `earliest`, `latest`, `percent_checked` or `show_original`.

## Formulas

A formula computes a value from the other properties of the row. Refer to a property with `prop("Name")`.

```
if(prop("Status") == "Done", "Shipped " + formatDate(prop("Released"), "D MMMM YYYY"), "Open")
```

- Values are numbers, text in single or double quotes, `true` and `false`, dates and lists.
- Operators: `+ - * / %`, `^` (power), `== != < <= > >=`, `and` (`&&`), `or` (`||`), `not` (`!`). `+` joins text when either side is text.
- Functions: `if`, `and`, `or`, `not`, `concat`, `length`, `contains`, `lower`, `upper`, `replace`, `round`, `floor`, `ceil`, `abs`, `min`, `max`, `now`, `today`, `dateAdd`, `dateBetween`, `formatDate`, `empty`, `toNumber`, `format`.
- Date units for `dateAdd` and `dateBetween`: `years`, `quarters`, `months`, `weeks`, `days`, `hours`, `minutes`, `seconds`.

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

Every view can choose its visible properties, filter rows, sort them, and group them (with the order of the groups, hidden groups and empty groups left out).

A filter has up to 50 conditions in groups nested up to 3 levels, and a view has up to 10 sorts. Filtering or sorting on a formula or rollup works on databases with up to 2,000 rows you can read.

## Rows and templates

Add rows one at a time, duplicate a row, or change or delete up to 500 rows at once. A deleted row goes to the trash like a page and can be restored for 30 days.

A template is a starting point for new rows: a name, a title, an icon, property values and a body. Create a row from a template to fill all of them at once. A template shows you only the linked rows and files you can read.

## Import and export CSV

**Export** writes the rows you can read as CSV, one column per property, filtered and ordered like a view if you choose one. An export holds at most 20,000 rows: filter the view first if you have more.

**Import** creates rows from a CSV file with a header row, up to 5,000 rows and 100 columns. Each column matches a property by name, or one you choose, or is skipped; columns that match nothing can become new text properties. An import is a dry run by default: it reports how each column maps and how many cells cannot be read as the property's type, and writes nothing. Run it again without the dry run to create the rows.

A CSV exported from Syna imports back.

This per-database CSV export is the only export Syna has. There is no export of a whole workspace.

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
