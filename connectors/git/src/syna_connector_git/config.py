"""Settings and credentials of a Git repository connection."""

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

from .remote import parse_url

#: Files imported when "Documentation" is on. A pattern without '/' matches the file name in
#: any folder; one with '/' matches the path from the root of the repository.
DOCUMENTATION_PATTERNS = (
    "README*",
    "CHANGELOG*",
    "CHANGES*",
    "HISTORY*",
    "CONTRIBUTING*",
    "SECURITY*",
    "*.md",
    "*.mdx",
    "*.markdown",
    "*.rst",
    "*.adoc",
    "*.asciidoc",
    "**/docs/**/*.txt",
    "**/doc/**/*.txt",
)

#: Never imported unless the admin removes them: vendored, generated and binary content.
DEFAULT_EXCLUDES = (
    "**/node_modules/**",
    "**/vendor/**",
    "**/dist/**",
    "**/build/**",
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "go.sum",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.svg",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.webp",
    "*.ico",
    "*.bmp",
    "*.tif",
    "*.tiff",
    "*.pdf",
    "*.zip",
    "*.tar",
    "*.gz",
    "*.tgz",
    "*.bz2",
    "*.xz",
    "*.7z",
    "*.rar",
    "*.jar",
    "*.war",
    "*.exe",
    "*.dll",
    "*.so",
    "*.dylib",
    "*.a",
    "*.o",
    "*.class",
    "*.pyc",
    "*.wasm",
    "*.bin",
    "*.woff",
    "*.woff2",
    "*.ttf",
    "*.otf",
    "*.eot",
    "*.mp3",
    "*.mp4",
    "*.mov",
    "*.avi",
    "*.wav",
    "*.psd",
    "*.sqlite",
    "*.db",
)

TEMPLATE_PLACEHOLDERS = ("{branch}", "{path}")

Pattern = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]

_BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/+-]*")


class GitConfig(BaseModel):
    url: str = Field(
        title="Repository address (HTTPS or SSH)",
        description=(
            "Use https://host/owner/repo.git, ssh://git@host/owner/repo.git or "
            "git@host:owner/repo.git. Keep HTTPS credentials in the connection secrets. "
            "SSH needs a deploy key secret and trusts the server host key on first use."
        ),
        examples=[
            "https://host/owner/repo.git",
            "ssh://git@host/owner/repo.git",
            "git@host:owner/repo.git",
        ],
    )
    branch: str = Field(
        default="",
        title="Branch",
        description="The branch to import. Leave empty to follow the default branch.",
    )
    documentation: bool = Field(
        default=True,
        title="Documentation",
        description=(
            "Import README, CHANGELOG and CONTRIBUTING files and every Markdown, MDX, "
            "reStructuredText and AsciiDoc file."
        ),
    )
    code: bool = Field(
        default=False,
        title="Source code",
        description="Also import the source files matching the code paths below.",
    )
    code_paths: list[Pattern] = Field(
        default_factory=list,
        title="Code paths",
        description=(
            "Patterns of the source files to import when 'Source code' is on, such as "
            "src/**/*.py or *.go. Nothing is imported from the code without them."
        ),
        examples=[["src/**/*.py", "*.go"]],
    )
    exclude_paths: list[Pattern] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDES),
        title="Always skip",
        description=(
            "Patterns of files never imported. The defaults skip dependencies, build output, "
            "lock files, minified files and binary files."
        ),
    )
    max_file_kb: int = Field(
        default=200,
        ge=1,
        le=10_240,
        title="Largest file (KB)",
        description="Files larger than this are skipped and listed in the import report.",
    )
    max_files: int = Field(
        default=2000,
        ge=1,
        le=100_000,
        title="Most files",
        description="Import at most this many files; documentation comes first.",
    )
    max_download_mb: int = Field(
        default=500,
        ge=1,
        le=20_000,
        title="Download limit (MB)",
        description=(
            "Stop when downloading the latest version of the repository needs more than this."
        ),
    )
    web_url_template: str | None = Field(
        default=None,
        title="File link",
        description=(
            "How to open a file on the website of the Git host, with {branch} and {path} as "
            "placeholders, for example https://git.example.com/acme/handbook/src/{branch}/"
            "{path}. Leave empty: it is derived for GitHub, GitLab, Bitbucket, Gitea, "
            "Forgejo and Azure DevOps, and other hosts link to the repository."
        ),
    )
    visibility: Literal["connection_level", "restricted"] = Field(
        default="connection_level",
        title="Visibility",
        description=(
            "'connection_level' stores the files at the level of the connection. Choose "
            "'restricted' for a repository only a few people may read: its files are then "
            "stored at the highest confidentiality level of the workspace."
        ),
    )

    @field_validator("url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        return parse_url(value).url

    @field_validator("branch", mode="before")
    @classmethod
    def _valid_branch(cls, value: Any) -> Any:
        # The setup wizard stores what discover returns as a list: take the only choice.
        if isinstance(value, list):
            if len(value) > 1:
                raise ValueError("choose a single branch")
            value = value[0] if value else ""
        if not isinstance(value, str):
            return value
        value = value.strip().removeprefix("refs/heads/")
        if value and not is_branch_name(value):
            raise ValueError("this is not a valid branch name")
        return value

    @field_validator("web_url_template")
    @classmethod
    def _valid_template(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if not value.startswith("https://") or re.search(r"[\x00-\x20\x7f]", value):
            raise ValueError("must be an https:// address without spaces")
        for placeholder in re.findall(r"\{[^{}]*\}", value):
            if placeholder not in TEMPLATE_PLACEHOLDERS:
                raise ValueError(f"unknown placeholder {placeholder}: use {{branch}} and {{path}}")
        return value

    @field_validator("code_paths", "exclude_paths")
    @classmethod
    def _valid_patterns(cls, value: list[str]) -> list[str]:
        for pattern in value:
            if re.search(r"[\x00-\x1f\x7f]", pattern):
                raise ValueError("a pattern must not contain control characters")
        return value


def is_branch_name(value: str) -> bool:
    """A branch name safe to put in a refspec: a subset of what git allows."""
    return bool(
        len(value) <= 250
        and _BRANCH.fullmatch(value)
        and ".." not in value
        and "//" not in value
        and not value.endswith(("/", ".", ".lock"))
        and "/." not in value
    )


class GitSecrets(BaseModel):
    username: SecretStr | None = Field(
        default=None,
        title="User name",
        description=(
            "Leave empty for a public repository or a token that needs no user name. "
            "Bitbucket and GitLab deploy tokens need the user name given with the token."
        ),
    )
    password_or_token: SecretStr | None = Field(
        default=None,
        title="Token or password",
        description=(
            "An access token with read access to the repository code. Leave empty for a "
            "public repository."
        ),
    )
    ssh_private_key: SecretStr | None = Field(
        default=None,
        title="SSH deploy key",
        description=(
            "Paste the complete multiline private key, including its BEGIN and END lines. "
            "Use a read-only deploy key without a passphrase."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "The secret entered in the webhook settings of the Git host. Needed only to "
            "receive pushes in real time."
        ),
    )
