"""Later syncs: the Drive change log, deletions and folders that move or change."""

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
    paths,
    removed,
)
from syna_connector_google_drive.connector import _digest
from syna_connector_sdk import ItemUpsert

POLICIES = "1PoliciesFolder"
POLICIES_FOLDER = folder(POLICIES, "Policies")


def handbook():
    """The Handbook folder after a first sync, with its Policies subfolder known."""
    source = drive()
    return source, cursor(**{POLICIES: _digest(POLICIES_FOLDER)})


async def test_a_modified_file_is_read_again_with_its_path():
    source, position = handbook()
    deep = folder("1DeepFolder", "Deep", POLICIES)
    source.add("GET", f"{DRIVE}/files/{POLICIES}", json=POLICIES_FOLDER)
    source.add("GET", f"{DRIVE}/files/1DeepFolder", json=deep)
    changes(source, "t1", [changed(file("1Doc", "Leave", parent="1DeepFolder"))], new_start="t2")
    export(source, "1Doc", "# Leave v2")

    result = await connect(source).pull(position)
    (item,) = result.upserts
    assert item.body == "# Leave v2"
    assert item.metadata["path"] == "Handbook / Policies / Deep"
    assert result.cursor["feeds"] == {"my-drive": "t2"}
    query = paths(source, "/changes")[0]
    assert query["pageToken"] == "t1"
    assert query["includeRemoved"] == "true"
    assert query["supportsAllDrives"] == query["includeItemsFromAllDrives"] == "true"
    assert "driveId" not in query


async def test_trashed_removed_and_moved_out_files_are_deleted():
    source, position = handbook()
    source.add(
        "GET", f"{DRIVE}/files/{MY_DRIVE_ROOT}", json={"id": MY_DRIVE_ROOT, "name": "My Drive"}
    )
    source.add("GET", f"{DRIVE}/files/1GoneParent00", status=404, json={"error": {"code": 404}})
    changes(
        source,
        "t1",
        [
            changed(file("1Trashed", "Old", trashed=True)),
            removed("1Deleted"),
            changed(file("1MovedOut", "Elsewhere", parent=MY_DRIVE_ROOT)),
            changed(file("1Orphan", "Orphan", parent="1GoneParent00")),
            # Never imported: no event.
            changed(file("1Photo", "photo.jpg", "image/jpeg", parent=MY_DRIVE_ROOT)),
            {"changeType": "drive", "driveId": "0ASomeDrive00", "removed": False},
        ],
    )
    result = await connect(source).pull(position)
    assert result.upserts == []
    assert result.deletes == ["1Trashed", "1Deleted", "1MovedOut", "1Orphan"]


async def test_each_page_of_changes_is_a_checkpoint():
    source, position = handbook()
    changes(source, "t1", [removed("1A")], following="t2")
    changes(source, "t2", [removed("1B")], new_start="t3")
    result = await connect(source).pull(position)
    assert result.deletes == ["1A", "1B"]
    assert [c["feeds"]["my-drive"] for c in result.checkpoints] == ["t1", "t2", "t3"]


async def test_parent_folders_are_looked_up_once_per_sync():
    source, position = handbook()
    source.add("GET", f"{DRIVE}/files/{POLICIES}", json=POLICIES_FOLDER)
    changes(
        source,
        "t1",
        [changed(file("1A", "A", parent=POLICIES)), changed(file("1B", "B", parent=POLICIES))],
    )
    export(source, "1A", "A")
    export(source, "1B", "B")
    await connect(source).pull(position)
    assert len(paths(source, f"/files/{POLICIES}")) == 1


async def test_a_renamed_folder_is_walked_again_with_the_new_path():
    source, position = handbook()
    renamed = folder(POLICIES, "Company policies")
    changes(source, "t1", [changed(renamed)])
    children(source, POLICIES, [file("1Leave", "Leave", parent=POLICIES)])
    export(source, "1Leave", "# Leave")
    result = await connect(source).pull(position)
    (item,) = result.upserts
    assert item.metadata["path"] == "Handbook / Company policies"
    assert result.cursor["folders"][POLICIES] == _digest(renamed)


async def test_a_folder_whose_content_changed_is_not_walked_again():
    source, position = handbook()
    changes(source, "t1", [changed(POLICIES_FOLDER)])
    result = await connect(source).pull(position)
    assert (result.upserts, result.deletes) == ([], [])
    assert paths(source, "/files") == []


async def test_a_trashed_folder_removes_everything_below_it():
    source, position = handbook()
    changes(source, "t1", [changed(folder(POLICIES, "Policies", trashed=True))])
    children(
        source,
        POLICIES,
        [folder("1Sub0000000", "Sub", POLICIES), file("1Leave", "Leave", parent=POLICIES)],
        trashed=True,
    )
    children(source, "1Sub0000000", [file("1Deep", "Deep", parent="1Sub0000000")], trashed=True)
    result = await connect(source).pull(position)
    assert result.deletes == ["1Leave", "1Deep"]
    assert POLICIES not in result.cursor["folders"]
    assert "1Sub0000000" not in result.cursor["folders"]


async def test_a_folder_moved_out_of_scope_removes_everything_below_it():
    source, position = handbook()
    source.add(
        "GET", f"{DRIVE}/files/{MY_DRIVE_ROOT}", json={"id": MY_DRIVE_ROOT, "name": "My Drive"}
    )
    changes(source, "t1", [changed(folder(POLICIES, "Policies", MY_DRIVE_ROOT))])
    children(source, POLICIES, [file("1Leave", "Leave", parent=POLICIES)], trashed=True)
    result = await connect(source).pull(position)
    assert result.deletes == ["1Leave"]


async def test_an_unknown_folder_outside_the_scope_is_ignored():
    source, position = handbook()
    source.add(
        "GET", f"{DRIVE}/files/{MY_DRIVE_ROOT}", json={"id": MY_DRIVE_ROOT, "name": "My Drive"}
    )
    changes(source, "t1", [changed(folder("1Private000", "Private", MY_DRIVE_ROOT))])
    result = await connect(source).pull(position)
    assert result.deletes == []
    assert paths(source, "/files") == []


async def test_a_folder_moved_into_scope_is_imported():
    source, position = handbook()
    changes(source, "t1", [changed(folder("1Arrived000", "Arrived"))])
    children(source, "1Arrived000", [file("1New", "New", parent="1Arrived000")])
    export(source, "1New", "new")
    result = await connect(source).pull(position)
    assert [item.metadata["path"] for item in result.upserts] == ["Handbook / Arrived"]


async def test_a_renamed_root_folder_updates_the_path_of_its_files():
    source, position = handbook()
    changes(source, "t1", [changed(folder(ROOT, "Team handbook", MY_DRIVE_ROOT))])
    children(source, ROOT, [file("1Welcome", "Welcome")])
    export(source, "1Welcome", "hi")
    result = await connect(source).pull(position)
    assert result.upserts[0].metadata["path"] == "Team handbook"


async def test_a_folder_added_to_the_connection_is_walked_then_followed():
    source, position = handbook()
    added = "1AddedFolder00"
    source.add("GET", f"{DRIVE}/files/{added}", json=folder(added, "Added", MY_DRIVE_ROOT))
    children(source, added, [file("1Fresh", "Fresh", parent=added)])
    export(source, "1Fresh", "fresh")
    changes(source, "t1", [])
    result = await connect(source, folders=[ROOT, added]).pull(position)
    assert [type(e).__name__ for e in result.events] == [
        "ItemUpsert",
        "Checkpoint",
        "Checkpoint",
        "Checkpoint",
    ]
    assert result.cursor["roots"] == [ROOT, added]
    # Both folders live in My Drive: one change log covers them, no new start token.
    assert paths(source, "/changes/startPageToken") == []


async def test_a_removed_folder_is_forgotten():
    source, position = handbook()
    changes(source, "t1", [removed(POLICIES)])
    result = await connect(source).pull(position)
    assert result.deletes == [POLICIES]
    assert POLICIES not in result.cursor["folders"]
    assert not any(isinstance(event, ItemUpsert) for event in result.events)
