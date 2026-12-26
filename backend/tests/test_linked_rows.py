"""The databases of a linked server, as the browser is told of them."""

import uuid

from syna.linked import schemas

ANN = uuid.uuid4()
ROW = {
    "id": str(uuid.uuid4()),
    "database_id": str(uuid.uuid4()),
    "title": "Plot 1",
    "level_rank": 0,
    "version": 3,
}
USERS = [{"id": str(ANN), "name": "Ann"}, {"id": str(uuid.uuid4()), "name": "Bob"}]


def test_a_result_says_which_whiteboard_it_opens() -> None:
    board = str(uuid.uuid4())
    hit = {
        "item_id": str(uuid.uuid4()), "item_type": "document", "workspace_name": "Community",
        "project_name": "General", "level_rank": 0, "whiteboard_id": board,
    }  # fmt: skip
    found = schemas.read(schemas.LinkedSearch, {"hits": [hit]})
    assert str(found.hits[0].whiteboard_id) == board


def test_a_text_that_reads_like_the_id_of_a_person_stays_that_text() -> None:
    row = schemas.row_out(ROW | {"values": {"note": str(ANN)}, "users": USERS})
    assert row.cells["note"].text == str(ANN)


def test_the_people_a_row_names_come_beside_its_values() -> None:
    values = {"who": [str(ANN)], "sum": {"type": "text", "value": str(ANN)}}
    body = {"rows": [ROW | {"values": values}], "users": USERS, "total": 1, "next_cursor": None}
    [row] = schemas.rows_out(body).rows
    assert row.cells["who"].names == [str(ANN)]
    assert row.cells["sum"].text == str(ANN)
    # Only those of this row.
    assert row.people == {str(ANN): "Ann"}


def _number(config: dict) -> schemas.LinkedProperty:
    ids = {name: str(uuid.uuid4()) for name in ("id", "workspace_id", "project_id")}
    prop = {"id": "size", "name": "Size", "type": "number", "config": config}
    body = ids | {"title": "Plots", "level_rank": 0, "breadcrumbs": [], "role": "editor"}
    body |= {"properties": [prop], "views": []}
    return schemas.database_out(body, read_only=False).properties[0]


def test_a_number_keeps_its_format_and_its_decimals() -> None:
    price = _number({"format": "euro", "precision": 4})
    assert (price.number_format, price.precision) == ("euro", 4)
    assert _number({}).precision is None
    # What no property can have is no reason to refuse the database.
    for wrong in (-1, 11, True, "2", 1.5):
        assert _number({"precision": wrong}).precision is None
