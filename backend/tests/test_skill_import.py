"""Skills imported from a zip in the Agent Skills format: a new skill from the list, a new
draft of a skill from inside it, every rule of the editor and of the archive, and access."""

import io
import re
import struct
import unicodedata
import warnings
import zipfile
from collections.abc import Callable

import pytest

from syna.skills import content, importing

from .conftest import Actor, World
from .test_skills import BODY, SCRIPT, approve, create, propose, publish, save, see_all

DESCRIPTION = "Use it when writing release notes for a client."
SKILL_MD = f'---\nname: release-notes\ndescription: "{DESCRIPTION}"\n---\n\n{BODY}'


def make_zip(
    files: dict[str, str | bytes],
    *,
    folder: str = "",
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compression) as archive:
        for path, text in files.items():
            archive.writestr(folder + path, text)
    return output.getvalue()


def skill_zip(**extra: str | bytes) -> dict[str, str | bytes]:
    return {"SKILL.md": SKILL_MD, "scripts/check.py": SCRIPT, **extra}


async def import_new(actor: Actor, project_id: str, data: bytes):
    return await actor.client.post(
        f"/projects/{project_id}/skills/import",
        files={"file": ("skill.zip", data, "application/zip")},
    )


async def import_draft(actor: Actor, skill_id: str, data: bytes, **form):
    return await actor.client.post(
        f"/skills/{skill_id}/import",
        files={"file": ("skill.zip", data, "application/zip")},
        data={key: str(value) for key, value in form.items()},
    )


def codes(response) -> list[str]:
    assert (response.status_code, response.json()["code"]) == (422, "skill.import_invalid")
    return [problem["code"] for problem in response.json()["params"]["errors"]]


# --- A new skill ----------------------------------------------------------------


async def test_a_zip_becomes_a_new_draft_reviewed_by_four_eyes(world: World) -> None:
    data = make_zip(
        skill_zip(**{"references/tone.md": "Friendly.", ".DS_Store": b"\x00\x01"}),
        folder="release-notes/",
    )
    created = await import_new(world.owner, world.general, data)
    assert created.status_code == 201, created.text
    skill = created.json()
    # The owner reads every level: the agent name is the name of the front matter.
    assert (skill["slug"], skill["name"]) == ("release-notes", "Release notes")
    assert (skill["description"], skill["body"]) == (DESCRIPTION, BODY)
    assert [f["path"] for f in skill["files"]] == ["references/tone.md", "scripts/check.py"]
    assert skill["level_rank"] == 10
    assert skill["published_number"] is None
    assert skill["open_proposal"] is None
    assert skill["has_unproposed_changes"] is True
    assert skill["issues"] == []

    # Always a draft: whoever imported it is its author, even when someone else proposes it.
    version = await propose(world.editor, skill)
    await see_all(world.owner, version)
    refused = await approve(world.owner, version)
    assert (refused.status_code, refused.json()["code"]) == (403, "skill.author_cannot_approve")
    await see_all(world.admin, version)
    assert (await approve(world.admin, version)).status_code == 200

    # The editor does not read every level: the name is derived, with a random suffix.
    mine = await import_new(world.editor, world.general, make_zip(skill_zip()))
    assert mine.status_code == 201, mine.text
    assert re.fullmatch(r"release-notes-[0-9a-f]{6}", mine.json()["slug"])
    # The owner's name is taken now.
    again = await import_new(world.owner, world.general, make_zip(skill_zip()))
    assert (again.status_code, again.json()["code"]) == (409, "skill.slug_taken")


async def test_a_downloaded_version_imports_back_unchanged(world: World) -> None:
    skill = await create(world.owner, world.general)
    version = await publish(world.owner, world.admin, skill)
    download = await world.owner.client.get(f"/skill-versions/{version['id']}/download")
    assert download.status_code == 200

    # Into the same skill: the very content of its draft, so nothing is saved.
    same = await import_draft(world.owner, skill["id"], download.content)
    assert same.status_code == 200, same.text
    assert same.json()["draft_revision"] == skill["draft_revision"]
    assert same.json()["draft_hash"] == skill["draft_hash"]

    # As a new skill of another project: the same files and front matter.
    other = await import_new(world.owner, world.secret, download.content)
    assert other.status_code == 201, other.text
    copy = other.json()
    assert copy["skill_md"] == skill["skill_md"]
    assert [(f["path"], f["sha256"]) for f in copy["files"]] == [
        (f["path"], f["sha256"]) for f in skill["files"]
    ]


async def test_only_editors_of_the_project_import(world: World) -> None:
    data = make_zip(skill_zip())
    viewer = await import_new(world.viewer, world.general, data)
    assert viewer.status_code == 403, viewer.text
    outsider = await import_new(world.outsider, world.general, data)
    assert (outsider.status_code, outsider.json()["code"]) == (404, "project.not_found")
    secret = await import_new(world.editor, world.secret, data)
    assert (secret.status_code, secret.json()["code"]) == (404, "project.not_found")

    skill = await create(world.editor, world.general)
    hidden = await import_draft(world.viewer, skill["id"], data)
    assert (hidden.status_code, hidden.json()["code"]) == (404, "skill.not_found")
    away = await import_draft(world.outsider, skill["id"], data)
    assert (away.status_code, away.json()["code"]) == (404, "skill.not_found")

    # Out of reach by level: the same answer as for a skill that does not exist.
    high = await create(world.owner, world.general, "Merger plan", level_rank=30)
    unseen = await import_draft(world.editor, high["id"], data)
    assert (unseen.status_code, unseen.json()["code"]) == (404, "skill.not_found")

    trashed = await world.editor.client.post(f"/skills/{skill['id']}/trash")
    assert trashed.status_code == 200
    in_trash = await import_draft(world.editor, skill["id"], data)
    assert in_trash.status_code in (404, 409), in_trash.text
    assert (await world.editor.client.get(f"/skills/{skill['id']}")).json()["body"] == BODY


async def test_the_skills_limit_holds_for_imports(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await create(world.editor, world.general)
    monkeypatch.setattr(content, "MAX_SKILLS_PER_PROJECT", 1)
    refused = await import_new(world.editor, world.general, make_zip(skill_zip()))
    assert (refused.status_code, refused.json()["code"]) == (409, "skill.limit_reached")


# --- A new draft of a skill -------------------------------------------------------


async def test_a_zip_replaces_the_draft_of_a_skill(world: World) -> None:
    skill = await create(world.editor, world.general)
    await save(world.editor, skill, put_files=[{"path": "references/old.md", "content": "Old."}])
    published = await publish(world.editor, world.admin, skill)
    assert published["number"] == 1
    current = (await world.editor.client.get(f"/skills/{skill['id']}")).json()

    data = make_zip(
        {
            # Another name in the front matter: the skill keeps its own.
            "SKILL.md": "---\nname: something-else\ndescription: Use it for notes.\n---\n\n"
            "New steps. Run `scripts/check.py`.\n",
            "scripts/check.py": SCRIPT + "\nmain()\n",
            "references/new.md": "New.",
        },
        folder="something-else/",
    )
    stale = await import_draft(
        world.editor, skill["id"], data, expected_revision=current["draft_revision"] - 1
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "skill.draft_conflict")

    imported = await import_draft(
        world.editor, skill["id"], data, expected_revision=current["draft_revision"]
    )
    assert imported.status_code == 200, imported.text
    draft = imported.json()
    assert (draft["slug"], draft["name"]) == (skill["slug"], skill["name"])
    assert draft["description"] == "Use it for notes."
    assert draft["body"] == "New steps. Run `scripts/check.py`.\n"
    assert [f["path"] for f in draft["files"]] == ["references/new.md", "scripts/check.py"]
    assert draft["draft_revision"] == current["draft_revision"] + 1
    # What clients receive does not change: version 1 stays published until another approval.
    assert draft["published_number"] == 1
    assert draft["has_unproposed_changes"] is True
    changes = {c["path"]: c["status"] for c in draft["file_changes"]}
    assert changes == {
        "scripts/check.py": "modified",
        "SKILL.md": "modified",
        "references/new.md": "added",
        "references/old.md": "removed",
    }
    # The save is one more revision of the draft, by who imported it.
    revisions = (await world.editor.client.get(f"/skills/{skill['id']}/draft-revisions")).json()
    assert revisions[0]["editor"]["user_id"] == str(world.editor.id)

    # An invalid zip changes nothing.
    broken = await import_draft(world.editor, skill["id"], make_zip({"notes.md": "x"}))
    assert codes(broken) == ["skill.archive_no_skill_md"]
    after = (await world.editor.client.get(f"/skills/{skill['id']}")).json()
    assert after["draft_revision"] == draft["draft_revision"]


# --- What a zip cannot hold ---------------------------------------------------------


def _symlink_zip() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("SKILL.md", SKILL_MD)
        link = zipfile.ZipInfo("references/passwd")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        archive.writestr(link, "/etc/passwd")
    return output.getvalue()


def _patched(data: bytes, name: bytes, *, size: int | None = None, flags: int | None = None):
    """The archive with the uncompressed size or the flags of an entry changed in both of its
    headers, as a crafted archive would declare them."""
    buffer = bytearray(data)
    for signature, flag_at, size_at, name_at in (
        (b"PK\x03\x04", 6, 22, 30),
        (b"PK\x01\x02", 8, 24, 46),
    ):
        start = 0
        while (start := buffer.find(signature, start)) != -1:
            length = struct.unpack_from("<H", buffer, start + (26 if name_at == 30 else 28))[0]
            if bytes(buffer[start + name_at : start + name_at + length]) == name:
                if size is not None:
                    struct.pack_into("<I", buffer, start + size_at, size)
                if flags is not None:
                    struct.pack_into("<H", buffer, start + flag_at, flags)
            start += 4
    return bytes(buffer)


def _many_entries() -> bytes:
    files: dict[str, str | bytes] = {"SKILL.md": SKILL_MD}
    files.update({f"d{n}/": "" for n in range(importing.MAX_ENTRIES)})
    return make_zip(files)


def _duplicate_entry() -> bytes:
    output = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("SKILL.md", SKILL_MD)
            archive.writestr("references/tone.md", "Friendly.")
            archive.writestr("references/tone.md", "Rude.")
    return output.getvalue()


def _renamed(data: bytes, old: bytes, new: bytes) -> bytes:
    """The archive with an entry renamed in both of its headers, to the same length."""
    assert len(old) == len(new)
    return data.replace(old, new)


def _entry_with_attributes(name: str, mode: int, text: str = "") -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("SKILL.md", SKILL_MD)
        entry = zipfile.ZipInfo(name)
        entry.create_system = 3
        entry.external_attr = mode << 16
        archive.writestr(entry, text)
    return output.getvalue()


def _version_needed(data: bytes, version: int) -> bytes:
    buffer = bytearray(data)
    start = buffer.find(b"PK\x01\x02")
    struct.pack_into("<H", buffer, start + 6, version)
    return bytes(buffer)


BIG = "a" * (300 * 1024)
NFC = unicodedata.normalize("NFC", "references/caf\u00e9.md")
NFD = unicodedata.normalize("NFD", "references/caf\u00e9.md")
NO_FRONT_MATTER = "# Release notes\n\nNo front matter.\n"

CASES: dict[str, tuple[Callable[[], bytes], list[str]]] = {
    "not a zip": (lambda: b"just some text", ["skill.archive_invalid"]),
    "too large": (
        lambda: b"PK" + b"0" * importing.MAX_ARCHIVE_BYTES,
        ["skill.archive_too_large"],
    ),
    "too many entries": (_many_entries, ["skill.archive_too_many_entries"]),
    "absolute path": (
        lambda: make_zip({**skill_zip(), "/etc/cron.d/x": "x"}),
        ["skill.archive_path_unsafe"],
    ),
    "parent folder": (
        lambda: make_zip({**skill_zip(), "references/../../evil.sh": "x"}),
        ["skill.archive_path_unsafe"],
    ),
    "backslash": (
        lambda: make_zip({**skill_zip(), "a\\..\\b.md": "x"}),
        ["skill.archive_path_unsafe"],
    ),
    "drive letter": (
        lambda: make_zip({**skill_zip(), "C:/x.md": "x"}),
        ["skill.archive_path_unsafe"],
    ),
    "symlink": (_symlink_zip, ["skill.archive_not_a_file"]),
    "case collision": (
        lambda: make_zip(skill_zip(**{"references/Tone.md": "a", "references/tone.md": "b"})),
        ["skill.file_path_conflict"],
    ),
    "unicode collision": (
        lambda: make_zip({**skill_zip(), NFC: "a", NFD: "b"}),
        ["skill.file_path_invalid", "skill.file_path_conflict"],
    ),
    "duplicate entry": (_duplicate_entry, ["skill.file_path_conflict"]),
    "nested archive": (
        lambda: make_zip(skill_zip(**{"data.zip": make_zip({"a.md": "a"})})),
        ["skill.file_type_not_allowed"],
    ),
    "archive under a text name": (
        lambda: make_zip(skill_zip(**{"notes.txt": make_zip({"a.md": "a"})})),
        ["skill.file_type_not_allowed"],
    ),
    "binary": (
        lambda: make_zip(skill_zip(**{"image.md": b"\xff\xd8\xff\xe0binary"})),
        ["skill.file_type_not_allowed"],
    ),
    "file too large": (
        lambda: make_zip(skill_zip(**{"references/big.md": BIG})),
        ["skill.file_too_large"],
    ),
    "skill too large": (
        lambda: make_zip(
            skill_zip(**{f"references/part{n}.md": "b" * (90 * 1024) for n in range(25)})
        ),
        ["skill.too_large"],
    ),
    "size declared smaller than the content": (
        lambda: _patched(
            make_zip(skill_zip(**{"references/big.md": BIG})), b"references/big.md", size=1000
        ),
        ["skill.archive_invalid"],
    ),
    "size declared larger than the limit": (
        lambda: _patched(
            make_zip(skill_zip(**{"references/a.md": "a"})), b"references/a.md", size=10**9
        ),
        ["skill.file_too_large"],
    ),
    "stored size declared smaller than the content": (
        lambda: _patched(
            make_zip(skill_zip(**{"references/a.md": "abcdef"}), compression=zipfile.ZIP_STORED),
            b"references/a.md",
            size=2,
        ),
        ["skill.archive_invalid"],
    ),
    "encrypted": (
        lambda: _patched(make_zip(skill_zip()), b"scripts/check.py", flags=0x1),
        ["skill.archive_encrypted"],
    ),
    "unsupported compression": (
        lambda: make_zip(skill_zip(), compression=zipfile.ZIP_BZIP2),
        ["skill.archive_compression_unsupported"],
    ),
    "too many files": (
        lambda: make_zip(skill_zip(**{f"references/n{n}.md": "x" for n in range(101)})),
        ["skill.too_many_files"],
    ),
    "invalid file name": (
        lambda: make_zip(skill_zip(**{"references/.hidden": "x", "references/con.md": "x"})),
        ["skill.file_path_invalid"],
    ),
    "NUL in a name": (
        lambda: _renamed(
            make_zip(skill_zip(**{"references/aXb.md": "x"})),
            b"references/aXb.md",
            b"references/a\x00b.md",
        ),
        ["skill.archive_path_unsafe"],
    ),
    "folder that is a link": (
        lambda: _entry_with_attributes("references/", 0o120777),
        ["skill.archive_not_a_file"],
    ),
    "file marked as a folder": (
        lambda: _entry_with_attributes("references/notes.md", 0o040755, "x"),
        ["skill.archive_not_a_file"],
    ),
    "folder and file with one path": (
        lambda: make_zip({**skill_zip(), "notes": "x", "Notes/": ""}),
        ["skill.file_path_conflict"],
    ),
    "zip version not supported": (
        lambda: _version_needed(make_zip(skill_zip()), 100),
        ["skill.archive_invalid"],
    ),
    "front matter with aliases": (
        lambda: make_zip(
            {
                "SKILL.md": "---\na: &a [x, x, x, x]\nb: &b [*a, *a, *a, *a]\n"
                "name: notes\ndescription: d\n---\n"
            }
        ),
        ["skill.archive_front_matter_invalid"],
    ),
    "front matter with a lone surrogate": (
        lambda: make_zip({"SKILL.md": '---\nname: notes\ndescription: "\\ud800"\n---\n'}),
        ["skill.archive_front_matter_invalid"],
    ),
    "no SKILL.md": (lambda: make_zip({"README.md": "x"}), ["skill.archive_no_skill_md"]),
    "two skills": (
        lambda: make_zip({"one/SKILL.md": SKILL_MD, "two/SKILL.md": SKILL_MD}),
        ["skill.archive_no_skill_md"],
    ),
    "no front matter": (
        lambda: make_zip({"SKILL.md": NO_FRONT_MATTER}),
        ["skill.archive_front_matter_invalid"],
    ),
    "front matter not YAML": (
        lambda: make_zip({"SKILL.md": "---\nname: [unclosed\n---\nBody\n"}),
        ["skill.archive_front_matter_invalid"],
    ),
    "front matter nested too deep": (
        lambda: make_zip({"SKILL.md": "---\nname: " + "[" * 15000 + "\n---\nBody\n"}),
        ["skill.archive_front_matter_invalid"],
    ),
    "no name or description": (
        lambda: make_zip({"SKILL.md": "---\nlicense: MIT\n---\nBody\n"}),
        ["skill.archive_name_missing", "skill.archive_description_missing"],
    ),
    "description too long": (
        lambda: make_zip({"SKILL.md": f"---\nname: notes\ndescription: {'d' * 4097}\n---\n"}),
        ["skill.archive_description_too_long"],
    ),
    "invalid agent name": (
        lambda: make_zip({"SKILL.md": "---\nname: Release Notes\ndescription: d\n---\n"}),
        ["skill.slug_invalid"],
    ),
    "reserved agent name": (
        lambda: make_zip(
            {
                "SKILL.md": f"---\nname: {content.RESERVED_SLUG_WORDS[0]}-notes\n"
                "description: d\n---\n"
            }
        ),
        ["skill.slug_reserved"],
    ),
    "empty zip": (lambda: make_zip({}), ["skill.archive_no_skill_md"]),
}


@pytest.mark.parametrize("case", list(CASES))
async def test_a_zip_that_breaks_a_rule_is_refused_with_every_problem(
    world: World, case: str
) -> None:
    build, expected = CASES[case]
    refused = await import_new(world.owner, world.general, build())
    found = codes(refused)
    assert set(expected) <= set(found), found
    assert (await world.owner.client.get(f"/projects/{world.general}/skills")).json() == []


async def test_every_problem_is_listed_at_once(world: World) -> None:
    data = make_zip(
        skill_zip(
            **{
                "references/big.md": BIG,
                "image.md": b"\xff\xfe\x00binary",
                "nested.zip": make_zip({"a": "a"}),
            }
        ),
        folder="release-notes/",
    )
    refused = await import_new(world.owner, world.general, data)
    errors = refused.json()["params"]["errors"]
    assert {(e["code"], e["path"]) for e in errors} == {
        ("skill.file_too_large", "release-notes/references/big.md"),
        ("skill.file_type_not_allowed", "release-notes/image.md"),
        ("skill.file_type_not_allowed", "release-notes/nested.zip"),
    }
    assert all(error["detail"] for error in errors)


async def test_a_new_draft_follows_the_same_rules(world: World) -> None:
    skill = await create(world.editor, world.general)
    refused = await import_draft(
        world.editor, skill["id"], make_zip(skill_zip(**{"references/../x.md": "x"}))
    )
    assert codes(refused) == ["skill.archive_path_unsafe"]
    # The front matter's name is not the agent name of an existing skill: not checked.
    renamed = make_zip({"SKILL.md": "---\nname: Not A Slug\ndescription: d\n---\nBody\n"})
    assert (await import_draft(world.editor, skill["id"], renamed)).status_code == 200


def test_reading_never_decompresses_past_the_limits() -> None:
    # Deflate turns 300 KB of one letter into a few hundred bytes: refused on what it
    # declares, before anything is read.
    data = make_zip(skill_zip(**{"references/big.md": BIG}))
    assert len(data) < 4096
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(data, new_skill=True)
    assert [p.code for p in raised.value.problems] == ["skill.file_too_large"]

    # Junk the archivers of macOS add is left out, the rest kept as written.
    junk = make_zip(
        {
            **skill_zip(),
            "__MACOSX/._SKILL.md": b"\x00\x05\x16\x07",
            "references/.DS_Store": b"\x00\x00\x00\x01Bud1",
        }
    )
    imported = importing.read_archive(junk, new_skill=True)
    assert imported.files == {"scripts/check.py": SCRIPT}
    assert (imported.name, imported.description, imported.body) == (
        "release-notes",
        DESCRIPTION,
        BODY,
    )


def test_every_tree_conflict_is_listed_and_invalid_paths_are_not_compared() -> None:
    data = make_zip(
        skill_zip(
            **{
                "notes": "a",
                "notes/a.md": "b",
                "refs": "c",
                "refs/b.md": "d",
                # Too long for a path: refused, never compared folder by folder.
                "/".join(["d"] * 200) + "/x.md": "e",
                # Far too long even for a name in a zip: refused before anything else.
                "/".join(["d"] * 20000) + "/x.md": "f",
            }
        )
    )
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(data, new_skill=True)
    found = [(p.code, p.path) for p in raised.value.problems]
    assert found.count(("skill.file_path_conflict", "notes/a.md")) == 1
    assert found.count(("skill.file_path_conflict", "refs/b.md")) == 1
    assert [code for code, _ in found].count("skill.file_path_invalid") == 1
    assert [code for code, _ in found].count("skill.archive_path_unsafe") == 1


async def test_what_the_editor_keeps_imports_back_as_it_was(world: World) -> None:
    # Line endings of the instructions, a long draft description and any valid file name.
    description = "d" * 1025
    data = make_zip(
        {
            "SKILL.md": f"---\r\nname: notes\r\ndescription: {description}\r\n---\r\n\r\n"
            "Step one.\r\nStep two.\r\n",
            "references/desktop.ini": "[Notes]\n",
            "__MACOSX/references/._desktop.ini": b"\x00\x05\x16\x07",
        }
    )
    created = await import_new(world.owner, world.general, data)
    assert created.status_code == 201, created.text
    skill = created.json()
    assert skill["body"] == "Step one.\r\nStep two.\r\n"
    assert skill["description"] == description
    assert [f["path"] for f in skill["files"]] == ["references/desktop.ini"]
    # The draft keeps it; a proposal does not.
    assert {"code": "description.too_long", "severity": "error", "path": None} in skill["issues"]
    refused = await world.owner.client.post(f"/skills/{skill['id']}/propose", json={})
    assert (refused.status_code, refused.json()["code"]) == (422, "skill.invalid")


async def test_the_agent_name_a_skill_gets_counts_toward_its_limits(world: World) -> None:
    # SKILL.md exactly at 100 KB with the name of the zip: the suffix of a derived name
    # takes it over, refused like any problem of the zip.
    description = "Use it for notes."
    base = content.size_of(content.render_skill_md("release-notes", description, ""))
    body = "x" * (content.MAX_FILE_BYTES - base - 1) + "\n"
    skill_md = content.render_skill_md("release-notes", description, body)
    assert content.size_of(skill_md) == content.MAX_FILE_BYTES
    data = make_zip({"SKILL.md": skill_md}, folder="release-notes/")
    refused = await import_new(world.editor, world.general, data)
    assert codes(refused) == ["skill.file_too_large"]
    assert refused.json()["params"]["errors"][0]["path"] == "release-notes/SKILL.md"
    assert (await import_new(world.owner, world.general, data)).status_code == 201


def _local_record(name: str, text: bytes) -> bytes:
    """The local header and data of a stored entry, as a zip writes it."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr(name, text)
        archive.fp.flush()  # type: ignore[union-attr]
        end = archive.start_dir
    return output.getvalue()[:end]


def _pointed_at(data: bytes, name: str, offset: int) -> bytes:
    """The archive with the listed entry ``name`` pointing at another local header."""
    buffer = bytearray(data)
    at = zipfile.ZipFile(io.BytesIO(data)).start_dir
    while buffer[at : at + 4] == b"PK\x01\x02":
        name_length, extra_length, comment_length = struct.unpack_from("<3H", buffer, at + 28)
        if buffer[at + 46 : at + 46 + name_length] == name.encode():
            struct.pack_into("<L", buffer, at + 42, offset)
        at += 46 + name_length + extra_length + comment_length
    return bytes(buffer)


def test_entries_are_read_as_their_local_headers_hold_them() -> None:
    # The local header names another file than the list does.
    renamed = make_zip(skill_zip(**{"references/a.md": "x"}))
    renamed = renamed.replace(b"references/a.md", b"references/b.md", 1)
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(renamed, new_skill=True)
    assert [(p.code, p.path) for p in raised.value.problems] == [
        ("skill.archive_invalid", "references/a.md")
    ]

    # One file holds the whole record of another, which the list points into: the data of
    # the first runs over the header of the second.
    inner = _local_record("b.md", b"hi")
    data = make_zip(
        {"SKILL.md": SKILL_MD, "a.md": inner, "b.md": "hi"}, compression=zipfile.ZIP_STORED
    )
    holder = zipfile.ZipFile(io.BytesIO(data)).getinfo("a.md")
    overlapping = _pointed_at(data, "b.md", holder.header_offset + 30 + len("a.md"))
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(overlapping, new_skill=True)
    assert [(p.code, p.path) for p in raised.value.problems] == [("skill.archive_invalid", "a.md")]


def test_entries_are_counted_in_the_list_not_only_in_its_end_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    understated = bytearray(_many_entries())
    end = len(understated) - 22
    struct.pack_into("<2H", understated, end + 8, 2, 2)

    # Refused before the list is read into entries.
    def listed(*args: object, **kwargs: object) -> None:
        raise AssertionError("the entries were listed")

    monkeypatch.setattr(importing.zipfile, "ZipFile", listed)
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(bytes(understated), new_skill=True)
    assert [p.code for p in raised.value.problems] == ["skill.archive_too_many_entries"]


def test_front_matter_values_that_are_not_text_are_named_as_such() -> None:
    def problems(skill_md: str) -> list[str]:
        with pytest.raises(importing.ArchiveError) as raised:
            importing.read_archive(make_zip({"SKILL.md": skill_md}), new_skill=True)
        return [p.code for p in raised.value.problems]

    # A number too long to write in decimals is no name, not a failure.
    huge = "0x" + "f" * 5000
    assert problems(f"---\nname: {huge}\ndescription: d\n---\n") == ["skill.archive_name_missing"]
    assert problems("---\n---\nBody.\n") == [
        "skill.archive_name_missing",
        "skill.archive_description_missing",
    ]


def test_a_file_under_files_conflicts_with_each_of_them() -> None:
    with pytest.raises(importing.ArchiveError) as raised:
        importing.read_archive(
            make_zip(skill_zip(a="1", **{"a/b": "2", "a/b/c": "3"})), new_skill=True
        )
    conflicts = {
        (p.path, p.params["other"])
        for p in raised.value.problems
        if p.code == "skill.file_path_conflict"
    }
    assert conflicts == {("a/b", "a"), ("a/b/c", "a"), ("a/b/c", "a/b")}
