"""Reading the text of each file: exports, downloads, size caps and refusals."""

import httpx
import pytest
from drive_fakes import (
    DOC,
    DRIVE,
    PDF,
    ROOT,
    SHEET,
    changes,
    children,
    connect,
    drive,
    export,
    file,
)
from syna_connector_google_drive.mapping import MAX_CHARS, clean_markdown, placeholder, text_content
from syna_connector_sdk import PermissionLostError
from syna_connector_sdk.testing import MockSource


def one_file(data: dict) -> MockSource:
    source = drive()
    children(source, ROOT, [data])
    changes(source, "start-1", [])
    return source


def refusal(reason: str) -> dict:
    return {"error": {"code": 403, "message": "Refused.", "errors": [{"reason": reason}]}}


def test_embedded_images_are_dropped_from_markdown():
    exported = (
        "# Plan\n\n![][image1]\n\nText with ![inline](data:image/png;base64,AAAA) image.\n\n"
        "[image1]: <data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAA>\n"
    )
    assert clean_markdown(exported).strip() == "# Plan\n\nText with  image."
    # Ordinary links and images stay.
    kept = "See [the site](https://acme.example) and ![logo](https://acme.example/l.png)."
    assert clean_markdown(kept) == kept


def test_long_text_is_cut_with_a_note():
    content = text_content("x" * (MAX_CHARS + 10), "text")
    assert content.state == "truncated"
    assert content.body.startswith("x" * MAX_CHARS + "\n\n[Truncated:")
    assert content.body.endswith(
        "[Truncated: this file is longer than 200,000 characters. "
        "Open it in Google Drive to read the rest.]"
    )
    exact = text_content("y" * MAX_CHARS, "text")
    assert (exact.state, len(exact.body)) == ("full", MAX_CHARS)


def test_line_endings_and_blank_edges_are_normalized():
    assert text_content("\r\na,b\r\n1,2\r\n\r\n", "text").body == "a,b\n1,2"


def test_placeholders_say_why_there_is_no_text():
    assert "too large" in placeholder(DOC, "too_large").body
    assert "does not allow downloading" in placeholder(PDF, "not_allowed").body
    word = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert placeholder(word, "not_imported").body.startswith("Word document in Google Drive.")


async def test_a_document_too_large_to_export_keeps_its_name_and_link():
    source = one_file(file("1Big", "Big", SHEET))
    source.add(
        "GET",
        f"{DRIVE}/files/1Big/export",
        status=403,
        json=refusal("exportSizeLimitExceeded"),
    )
    (item,) = (await connect(source).pull()).upserts
    assert item.metadata["content"] == "too_large"
    assert item.url == "https://docs.google.com/document/d/1Big/edit"


async def test_a_document_whose_owner_forbids_copies():
    source = one_file(file("1Locked", "Locked"))
    source.add("GET", f"{DRIVE}/files/1Locked/export", status=403, json=refusal("cannotExportFile"))
    (item,) = (await connect(source).pull()).upserts
    assert item.metadata["content"] == "not_allowed"


async def test_another_refusal_while_exporting_is_raised():
    source = one_file(file("1Odd", "Odd"))
    source.add("GET", f"{DRIVE}/files/1Odd/export", status=403, json=refusal("forbidden"))
    with pytest.raises(PermissionLostError):
        await connect(source).pull()


async def test_a_long_document_is_truncated():
    source = one_file(file("1Long", "Long"))
    export(source, "1Long", "word " * MAX_CHARS)
    (item,) = (await connect(source).pull()).upserts
    assert item.metadata["content"] == "truncated"
    assert len(item.body) < MAX_CHARS + 200


async def test_an_empty_text_file():
    source = one_file(file("1Empty", "empty.txt", "text/plain", size="0"))
    source.add("GET", f"{DRIVE}/files/1Empty", params={"alt": "media"}, status=416, text="")
    (item,) = (await connect(source).pull()).upserts
    assert (item.body, item.metadata["content"]) == ("", "full")


async def test_a_text_file_in_another_encoding_is_still_readable():
    source = one_file(file("1Latin", "latin.txt", "text/plain"))
    source.add(
        "GET",
        f"{DRIVE}/files/1Latin",
        params={"alt": "media"},
        handler=lambda request: httpx.Response(200, content="caf\xe9".encode("latin-1")),
    )
    (item,) = (await connect(source).pull()).upserts
    assert item.body == "caf�"


async def test_a_text_file_larger_than_the_cap_is_truncated():
    source = one_file(file("1Huge", "huge.txt", "text/plain", size=str(10 * MAX_CHARS)))
    source.add("GET", f"{DRIVE}/files/1Huge", params={"alt": "media"}, text="z" * (MAX_CHARS + 1))
    (item,) = (await connect(source).pull()).upserts
    assert item.metadata["content"] == "truncated"


async def test_untitled_files_and_missing_links_still_open_in_drive():
    source = one_file(file("1NoName", "", webViewLink=None, owners=None, lastModifyingUser=None))
    export(source, "1NoName", "text")
    (item,) = (await connect(source).pull()).upserts
    assert item.title == "Untitled"
    assert item.url == "https://drive.google.com/file/d/1NoName/view"
    assert item.author is None
