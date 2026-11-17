"""Files below a folder with limited access: skipped by default, imported and flagged on request."""

from drive_fakes import (
    DRIVE,
    MY_DRIVE_ROOT,
    ROOT,
    changed,
    changes,
    children,
    connect,
    cursor,
    drive,
    export,
    file,
    folder,
)
from syna_connector_google_drive import GoogleDriveConnector
from syna_connector_google_drive.connector import _digest

BOARD = "1BoardFolder00"
MINUTES = "1MinutesFolder"


def flags(result) -> dict[str, bool]:
    return {item.external_id: item.restricted for item in result.upserts}


def handbook(*, limited: bool):
    """Handbook holds a Board folder (limited or not) with a Minutes subfolder."""
    source = drive()
    children(source, ROOT, [folder(BOARD, "Board", limited=limited), file("1Open", "Open")])
    children(
        source,
        BOARD,
        [folder(MINUTES, "Minutes", BOARD), file("1Budget", "Budget", parent=BOARD)],
    )
    children(source, MINUTES, [file("1March", "March", parent=MINUTES)])
    for file_id in ("1Open", "1Budget", "1March"):
        export(source, file_id, file_id)
    changes(source, "start-1", [])
    return source


def test_the_option_defaults_to_skip():
    config = GoogleDriveConnector.manifest.config_model(auth="oauth")
    assert config.restricted_content == "skip"
    field = type(config).model_fields["restricted_content"]
    assert field.title
    assert "limited access" in field.description


async def test_skip_removes_everything_below_a_limited_folder():
    source = handbook(limited=True)
    result = await connect(source).pull()
    assert flags(result) == {"1Open": False}
    assert result.deletes == ["1Budget", "1March"]
    exported = {r.url.path for r in source.requests if r.url.path.endswith("/export")}
    assert exported == {"/drive/v3/files/1Open/export"}


async def test_import_flags_everything_below_a_limited_folder():
    result = await connect(handbook(limited=True), restricted_content="import").pull()
    assert flags(result) == {"1Open": False, "1Budget": True, "1March": True}
    assert result.deletes == []


async def test_nothing_is_flagged_without_limited_folders():
    result = await connect(handbook(limited=False), restricted_content="import").pull()
    assert flags(result) == {"1Open": False, "1Budget": False, "1March": False}


async def test_a_limited_chosen_folder_defines_the_audience_itself():
    source = drive(folder(ROOT, "Handbook", MY_DRIVE_ROOT, limited=True))
    children(source, ROOT, [file("1Open", "Open")])
    export(source, "1Open", "open")
    changes(source, "start-1", [])
    assert flags(await connect(source).pull()) == {"1Open": False}


async def test_a_changed_file_below_a_limited_folder():
    for mode, expected_upserts, expected_deletes in (
        ("skip", {}, ["1March"]),
        ("import", {"1March": True}, []),
    ):
        source = drive()
        source.add("GET", f"{DRIVE}/files/{MINUTES}", json=folder(MINUTES, "Minutes", BOARD))
        source.add("GET", f"{DRIVE}/files/{BOARD}", json=folder(BOARD, "Board", limited=True))
        changes(source, "t1", [changed(file("1March", "March", parent=MINUTES))])
        export(source, "1March", "minutes")
        result = await connect(source, restricted_content=mode).pull(cursor())
        assert flags(result) == expected_upserts
        assert result.deletes == expected_deletes


async def test_a_folder_becoming_limited_removes_its_content():
    source = drive()
    position = cursor(**{BOARD: _digest(folder(BOARD, "Board"))})
    changes(source, "t1", [changed(folder(BOARD, "Board", limited=True))])
    children(source, BOARD, [file("1Budget", "Budget", parent=BOARD)])
    result = await connect(source).pull(position)
    assert result.deletes == ["1Budget"]
    assert result.upserts == []


async def test_a_folder_becoming_limited_flags_its_content_on_import():
    source = drive()
    position = cursor(**{BOARD: _digest(folder(BOARD, "Board"))})
    changes(source, "t1", [changed(folder(BOARD, "Board", limited=True))])
    children(source, BOARD, [file("1Budget", "Budget", parent=BOARD)])
    export(source, "1Budget", "budget")
    result = await connect(source, restricted_content="import").pull(position)
    assert flags(result) == {"1Budget": True}


async def test_a_folder_no_longer_limited_brings_its_content_back_unflagged():
    source = drive()
    position = cursor(**{BOARD: _digest(folder(BOARD, "Board", limited=True))})
    changes(source, "t1", [changed(folder(BOARD, "Board"))])
    children(source, BOARD, [file("1Budget", "Budget", parent=BOARD)])
    export(source, "1Budget", "budget")
    result = await connect(source).pull(position)
    assert flags(result) == {"1Budget": False}
