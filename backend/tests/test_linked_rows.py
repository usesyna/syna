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
