from collections import Counter

import pytest
from github_fakes import REPO_ID, repository, sha_of
from syna_connector_github import GitHubConfig
from syna_connector_github.files import PathFilter, describe_skipped, file_item, select_files
from syna_connector_github.mapping import Repository

REPO = Repository.from_api(repository())


def classify(path: str, **config) -> str | None:
    return PathFilter(GitHubConfig(**config)).classify(path)


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "readme.txt",
        "Readme",
        "packages/api/README.md",
        "CHANGELOG",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "docs/index.md",
        "docs/guide/setup.txt",
        "doc/notes.rst",
        "adr/0001-use-postgres.md",
        "notes/design.rst",
        "a/b/c/manual.adoc",
        "site/page.mdx",
        "handbook.md",
    ],
)
def test_documentation_is_imported_by_default(path):
    assert classify(path) == "document"


@pytest.mark.parametrize(
    "path",
    [
        "src/app.py",
        "LICENSE",
        "package.json",
        "notes.txt",
        "node_modules/left-pad/README.md",
        "web/node_modules/left-pad/README.md",
        "vendor/lib/docs.md",
        "dist/readme.md",
        "docs/build/index.md",
        "docs/logo.png",
        "docs/diagram.SVG",
        "docs/spec.pdf",
        "docs/fonts/a.woff2",
        "docs/yarn.lock",
        "docs/package-lock.json",
        "docs/app.min.js",
        "docs/app.js.map",
    ],
)
def test_other_files_and_the_default_exclusions_are_left_out(path):
    assert classify(path) is None


def test_documentation_can_be_turned_off():
    assert classify("README.md", documentation=False) is None


def test_source_code_is_opt_in_and_needs_paths():
    assert classify("src/app/main.py") is None
    assert classify("src/app/main.py", code=True) is None
    assert classify("src/app/main.py", code_paths=["src/**/*.py"]) is None
    chosen = {"code": True, "code_paths": ["src/**/*.py", "cmd/*.go"]}
    assert classify("src/app/main.py", **chosen) == "code"
    assert classify("src/main.py", **chosen) == "code"
    assert classify("cmd/run.go", **chosen) == "code"
    assert classify("cmd/deep/run.go", **chosen) is None
    assert classify("tests/test_main.py", **chosen) is None
    assert classify("README.md", **chosen) == "document"


def test_exclusions_always_win():
    chosen = {"code": True, "code_paths": ["**/*.py"]}
    assert classify("vendor/pkg/mod.py", **chosen) is None
    assert classify("src/mod.py", **chosen, exclude_paths=["src/**"]) is None
    assert classify("docs/a.md", exclude_paths=["docs/**"]) is None
    assert classify("docs/a.md", exclude_paths=[]) == "document"


def test_patterns_ignore_case_and_blank_entries():
    config = GitHubConfig(code=True, code_paths=[" SRC/**/*.PY ", ""], exclude_paths=[" "])
    assert config.code_paths == ["SRC/**/*.PY"]
    assert config.exclude_paths == []
    assert PathFilter(config).classify("src/Util.py") == "code"


def test_braces_offer_alternatives():
    config = {"code": True, "code_paths": ["src/**/*.{ts,tsx}"], "exclude_paths": []}
    assert classify("src/a/b.tsx", **config) == "code"
    assert classify("src/a/b.ts", **config) == "code"
    assert classify("src/a/b.js", **config) is None


def test_folders_with_nothing_to_import_can_be_skipped():
    filter_ = PathFilter(GitHubConfig())
    assert filter_.prunes("node_modules")
    assert filter_.prunes("web/node_modules/left-pad")
    assert filter_.prunes("dist")
    assert not filter_.prunes("docs")
    assert not filter_.prunes("src")


def tree_entry(path: str, size: int = 10, **fields) -> dict:
    return {
        "path": path,
        "type": "blob",
        "mode": "100644",
        "sha": sha_of(path.encode()),
        "size": size,
        **fields,
    }


def test_selection_is_sorted_and_reports_what_was_left_out():
    config = GitHubConfig(max_file_size_kb=1, max_files_per_repository=2)
    entries = [
        tree_entry("docs/c.md"),
        tree_entry("docs/big.md", size=2048),
        tree_entry("docs/a.md"),
        tree_entry("src/app.py"),
        tree_entry("docs/b.md"),
        tree_entry("docs/link.md", mode="120000"),
    ]
    chosen, skipped = select_files(entries, config)
    assert [entry["path"] for entry in chosen] == ["docs/a.md", "docs/b.md"]
    assert dict(skipped) == {"too_large": 1, "over_limit": 1}
    assert describe_skipped(skipped, config) == [
        "Skipped 1 file larger than 1 KB.",
        "Skipped 1 file beyond the limit of 2 per repository.",
    ]


def test_skipped_files_are_described_in_plain_language():
    config = GitHubConfig()
    sentences = describe_skipped(Counter(too_large=3, over_limit=12, binary=2), config)
    assert sentences == [
        "Skipped 3 files larger than 200 KB.",
        "Skipped 12 files beyond the limit of 2000 per repository.",
        "Skipped 2 files that could not be read as text.",
    ]
    assert describe_skipped(Counter(), config) == []


def make(path: str, text: str | bytes, kind: str = "document", **fields):
    content = text.encode() if isinstance(text, str) else text
    return file_item(REPO, "main", path, sha_of(content), content, kind, **fields)


def test_markdown_takes_its_title_from_the_first_heading_and_loses_its_front_matter():
    text = "---\ntitle: Ignored\ntags: [a]\n---\n\nSome text\n\n## Setup ##\n# Real\n"
    item = make("docs/intro.md", text)
    assert item.title == "Setup"
    assert item.body == "\nSome text\n\n## Setup ##\n# Real\n"
    assert item.body_format == "markdown"
    assert item.type == "document"
    assert item.external_id == f"{REPO_ID}:file:docs/intro.md"
    assert (item.parent_external_id, item.parent_is_scope) == (f"{REPO_ID}:files", True)
    assert item.url == "https://github.com/octo/app/blob/main/docs/intro.md"
    assert item.metadata == {
        "repository": "octo/app",
        "path": "docs/intro.md",
        "branch": "main",
        "sha": sha_of(text.encode()),
    }


def test_a_heading_inside_a_code_block_is_not_a_title():
    item = make("guide.md", "```sh\n# install\n```\n\n# Guide\n")
    assert item.title == "Guide"
    assert make("empty.md", "no heading here").title == "empty.md"
    assert make("page.mdx", "# Page\r\n\r\ntext\r\n").body == "# Page\n\ntext\n"


def test_other_documentation_is_plain_text_named_after_its_file():
    item = make("docs/setup.rst", "Setup\n=====\n\nRun it.\n")
    assert (item.title, item.body_format) == ("setup.rst", "text")
    assert item.body == "Setup\n=====\n\nRun it.\n"
    assert make("README", "just text").title == "README"


def test_source_code_goes_in_a_fenced_block_with_its_language():
    item = make("src/app.py", "def run():\n    return 1\n", kind="code", restricted=True)
    assert item.type == "code"
    assert item.title == "app.py"
    assert item.body == "```python\ndef run():\n    return 1\n```\n"
    assert item.body_format == "markdown"
    assert item.restricted is True
    assert item.metadata["language"] == "python"


def test_the_fence_is_longer_than_any_run_of_backticks_in_the_code():
    item = make("src/doc.py", 'text = """\n```\n````\n"""\n', kind="code")
    assert item.body.startswith("`````python\n")
    assert item.body.endswith("\n`````\n")


def test_binary_content_is_not_an_item():
    assert make("docs/data.dat", b"abc\0def") is None
    assert make("docs/odd.txt", b"\xff\xfe\xfa\xfb") is None


def test_the_link_follows_the_branch_and_quotes_odd_characters():
    content = b"# A"
    item = file_item(REPO, "feature/x y", "docs/a b#1.md", "s", content, "document")
    assert item.url == "https://github.com/octo/app/blob/feature/x%20y/docs/a%20b%231.md"
