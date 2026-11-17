import pytest
from git_fakes import URL
from syna_connector_git import DOCUMENTATION_PATTERNS, GitConfig
from syna_connector_git.files import (
    RepoFile,
    TreeEntry,
    asciidoc_title,
    compile_patterns,
    default_web_template,
    fenced,
    file_item,
    file_link,
    markdown_title,
    rst_title,
    select_files,
    unreadable_reason,
)
from syna_connector_git.remote import parse_url

DOCS = compile_patterns(DOCUMENTATION_PATTERNS)


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "README",
        "readme.rst",
        "packages/api/README.md",
        "CHANGELOG.md",
        "CONTRIBUTING",
        "docs/guide/install.md",
        "adr/0001-record.md",
        "notes.mdx",
        "manual.adoc",
        "deep/docs/faq.txt",
        "docs/intro.txt",
    ],
)
def test_documentation_patterns_match(path: str):
    assert DOCS.fullmatch(path)


@pytest.mark.parametrize(
    "path", ["src/app.py", "requirements.txt", "docs/conf.py", "LICENSE", "docs/logo.png"]
)
def test_documentation_patterns_leave_the_rest(path: str):
    assert not DOCS.fullmatch(path)


def test_glob_semantics():
    anchored = compile_patterns(["src/*.py"])
    assert anchored.fullmatch("src/app.py")
    assert not anchored.fullmatch("src/sub/app.py")
    assert not anchored.fullmatch("lib/src/app.py")
    deep = compile_patterns(["src/**/*.py"])
    assert deep.fullmatch("src/app.py")
    assert deep.fullmatch("src/a/b/app.py")
    anywhere = compile_patterns(["*.go"])
    assert anywhere.fullmatch("cmd/server/main.go")
    folder = compile_patterns(["/docs/"])
    assert folder.fullmatch("docs/a/b.md")
    assert not folder.fullmatch("x/docs/b.md")
    single = compile_patterns(["file?.txt"])
    assert single.fullmatch("file1.txt")
    assert not single.fullmatch("file10.txt")
    literal = compile_patterns(["a+b(c).md"])
    assert literal.fullmatch("a+b(c).md")
    assert compile_patterns(["Src/**"]).fullmatch("src/x.py")  # Case does not matter.
    assert compile_patterns([" ", "/"]) is None


def entry(path: str, size: int = 10, mode: str = "100644", kind: str = "blob") -> TreeEntry:
    return TreeEntry(path, mode, kind, path.encode().hex().ljust(40, "0")[:40], size)


def test_selection_applies_patterns_limits_and_order():
    config = GitConfig(
        url=URL, code=True, code_paths=["src/**", "*.json"], max_files=3, max_file_kb=1
    )
    selection = select_files(
        [
            entry("src/a.py"),
            entry("src/b.py"),
            entry("README.md"),
            entry("docs/big.md", size=2048),
            entry("docs/link.md", mode="120000"),
            entry("vendor/lib", mode="160000", kind="commit"),
            entry("package-lock.json"),
            entry("node_modules/x/README.md"),
            entry("src/tool.sh", mode="100755"),
        ],
        config,
        URL,
    )
    assert [f.path for f in selection.files.values()] == ["README.md", "src/a.py", "src/b.py"]
    assert [f.kind for f in selection.files.values()] == ["documentation", "code", "code"]
    assert selection.too_large == ["docs/big.md"]
    assert selection.over_limit == ["src/tool.sh"]
    assert selection.links == ["docs/link.md"]
    assert selection.submodules == ["vendor/lib"]


def test_titles():
    assert markdown_title("Intro text\n\n## Setup ##\n") == "Setup"
    assert markdown_title("Guide\n=====\n\nBody") == "Guide"
    assert markdown_title("```sh\n# not a title\n```\n# Real title\n") == "Real title"
    assert markdown_title("---\ntitle: Front\n---\n# After front matter\n") == "After front matter"
    assert markdown_title("    # indented code\n") is None
    assert markdown_title("No heading at all") is None
    assert rst_title("=====\nTitle\n=====\n\nSection\n-------\n") == "Title"
    assert rst_title("Install\n=======\n") == "Install"
    assert rst_title("Short\n==\n") is None
    assert asciidoc_title(":toc:\n= User Manual\n\n== Chapter\n") == "User Manual"


def test_fences_cannot_be_closed_by_the_content():
    text = "Use ``` to start a block, or ````."
    block = fenced(text, "markdown")
    assert block.startswith("`````markdown\n")
    assert block.endswith("\n`````")


def test_binary_and_lfs_content():
    assert unreadable_reason(b"plain text") is None
    assert unreadable_reason(b"\x89PNG\x00") == "binary"
    assert unreadable_reason(b"version https://git-lfs.github.com/spec/v1\noid sha256:x\n") == "lfs"


def item_for(path: str, content: bytes, **config):
    remote = parse_url(URL)
    file = RepoFile("k" * 24, path, "a" * 40, len(content), "code")
    return file_item(
        file, content, config=GitConfig(url=URL, **config), remote=remote, branch="main", commit="c"
    )


def test_items_by_kind_of_file():
    dockerfile = item_for("deploy/Dockerfile", b"FROM python:3.12\n")
    assert dockerfile.body == "Path: `deploy/Dockerfile`\n\n```dockerfile\nFROM python:3.12\n```"
    readme = item_for("README", b"\xef\xbb\xbfPlain readme\n")
    assert (readme.title, readme.body_format) == ("README", "text")
    assert readme.body == "Path: README\n\nPlain readme\n"
    rst = item_for("docs/index.rst", b"Welcome\n=======\n")
    assert (rst.title, rst.body_format) == ("Welcome", "text")
    broken = item_for("notes.md", b"# Caf\xe9\n")
    assert broken.title == "Caf�"


def test_links():
    remote = parse_url(URL)
    template = "https://code.example.com/{branch}/{path}"
    assert file_link(template, remote, "feature/x", "docs/a b#c.md") == (
        "https://code.example.com/feature/x/docs/a%20b%23c.md"
    )
    assert file_link(None, remote, "main", "README.md") == "https://git.example.com/acme/handbook"
    gitea = parse_url("https://gitea.example.org/team/docs.git")
    assert default_web_template(gitea) == (
        "https://gitea.example.org/team/docs/src/branch/{branch}/{path}"
    )
    gitlab = parse_url("https://gitlab.example.org/group/sub/docs.git")
    assert default_web_template(gitlab) == (
        "https://gitlab.example.org/group/sub/docs/-/blob/{branch}/{path}"
    )
    assert default_web_template(remote) is None
