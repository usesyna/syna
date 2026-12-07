"""The rules of the content of a skill: paths, limits, hashes and what a script touches."""

import pytest

from syna.skills import content

SCRIPT = """#!/usr/bin/env python3
import subprocess
import requests

def main():
    data = requests.get("https://api.example.com/releases").json()
    with open("notes.md", "w") as out:
        out.write(str(data))
    subprocess.run(["git", "log"])
"""


def test_paths_files_and_limits() -> None:
    assert content.check_path("scripts/check.py") == "scripts/check.py"
    for path in (
        "../x", "/abs", "a//b", ".env", "dir/.hidden", "SKILL.md", ".syna.json", "a\\b",
        # Windows writes these as SKILL.md, or as devices.
        "SKILL.md.", "notes.", "dir./a.md", "CON", "nul.txt", "scripts/com1.py", "Lpt9.md",
    ):  # fmt: skip
        with pytest.raises(content.ContentError) as error:
            content.check_path(path)
        assert error.value.code == "skill.file_path_invalid", path
    for path in ("bundle.zip", "tool.exe", "lib.so", "data.tar"):
        with pytest.raises(content.ContentError) as error:
            content.check_path(path)
        assert error.value.code == "skill.file_type_not_allowed"
    with pytest.raises(content.ContentError) as error:
        content.check_file("notes.txt", "a\x00b")
    assert error.value.code == "skill.file_type_not_allowed"
    # An archive is refused by what it holds, whatever its name says.
    tar_header = "notes.md".ljust(257, " ") + "ustar  "
    for archive in ("!<arch>\ndebian-binary   ", "PK\x03\x04rest", tar_header, "070701000"):
        with pytest.raises(content.ContentError) as error:
            content.check_file("notes.txt", archive)
        assert error.value.code == "skill.file_type_not_allowed", archive
    for text in ("BZh is a prefix", "PK is fine", "console.log(1)", "contact.md"):
        content.check_file("notes.txt", text)
    content.check_path("references/contact.md")
    content.check_path("console.md")
    with pytest.raises(content.ContentError) as error:
        content.check_file("notes.txt", "x" * (content.MAX_FILE_BYTES + 1))
    assert (error.value.code, error.value.status) == ("skill.file_too_large", 413)
    for paths in (["scripts", "scripts/check.py"], ["Notes.md", "notes.md"], ["A/b", "a"]):
        with pytest.raises(content.ContentError) as error:
            content.check_tree(paths)
        assert error.value.code == "skill.file_path_conflict", paths
    content.check_tree(["scripts/a.py", "scripts/b.py", "Scripts.md"])
    with pytest.raises(content.ContentError):
        content.check_path("SKILL.md/notes.md")
    big = {f"ref/{index}.md": "x" * 90_000 for index in range(25)}
    with pytest.raises(content.ContentError) as error:
        content.check_snapshot(content.Snapshot("notes", "Notes", "d", "", big))
    assert error.value.code == "skill.too_large"

    assert content.slugify("Note di rilascio, v2!") == "note-di-rilascio-v2"
    # A folder named after a device cannot be written on Windows: the name gets a suffix.
    assert content.slugify("Con") == "con-skill"
    assert content.slugify("LPT1") == "lpt1-skill"
    assert content.slugify("Console") == "console"
    with pytest.raises(content.ContentError) as error:
        content.check_slug("aux")
    assert error.value.code == "skill.slug_unportable"
    assert content.validate(content.Snapshot("nul", "Nul", "d", "Steps.", {})) == [
        content.Issue("slug.unportable", "error")
    ]
    for slug in ("Bad", "a--b", "-a", "x" * 65):
        with pytest.raises(content.ContentError):
            content.check_slug(slug)
    with pytest.raises(content.ContentError) as error:
        content.check_slug("claude-helper")
    assert error.value.code == "skill.slug_reserved"


def test_scripts_and_what_they_touch() -> None:
    assert content.is_script("scripts/run.txt", "")
    assert content.is_script("tool.py", "")
    assert content.is_script("tool", "#!/bin/sh\n")
    assert not content.is_script("references/tone.md", "# Tone")

    hints = {(hint.kind, hint.match) for hint in content.touches("scripts/check.py", SCRIPT)}
    assert ("network", "requests") in hints
    assert ("network", "https://api.example.com/releases") in hints
    assert ("programs", "subprocess") in hints
    assert ("files", "open(") in hints

    shell = "#!/bin/bash\nset -e\nVERSION=1 git tag v$VERSION\ncurl -s https://x.example | jq .\n"
    hints = {(hint.kind, hint.match) for hint in content.touches("scripts/tag.sh", shell)}
    assert {("programs", "git"), ("programs", "jq"), ("network", "curl")} <= hints
    assert ("programs", "set") not in hints
    assert content.touches("scripts/quiet.py", "print('hello')\n") == []


def test_the_hash_covers_every_file_and_the_name() -> None:
    base = content.Snapshot("notes", "Notes", "When", "Body", {"a.md": "A"})
    same = content.Snapshot("notes", "Notes", "When", "Body", {"a.md": "A"})
    assert content.content_hash(base) == content.content_hash(same)
    for changed in (
        content.Snapshot("notes", "Notes!", "When", "Body", {"a.md": "A"}),
        content.Snapshot("notes", "Notes", "When?", "Body", {"a.md": "A"}),
        content.Snapshot("notes", "Notes", "When", "Body.", {"a.md": "A"}),
        content.Snapshot("notes", "Notes", "When", "Body", {"a.md": "B"}),
        content.Snapshot("notes", "Notes", "When", "Body", {"b.md": "A"}),
    ):
        assert content.content_hash(changed) != content.content_hash(base)
    rendered = content.render_skill_md("notes", 'Say "hi"', "Body")
    assert rendered == '---\nname: "notes"\ndescription: "Say \\"hi\\""\n---\n\nBody\n'
    # A name YAML would read as a boolean, a null or a number stays a string.
    for slug in ("true", "null", "123"):
        assert content.render_skill_md(slug, "d", "").startswith(f'---\nname: "{slug}"\n')
