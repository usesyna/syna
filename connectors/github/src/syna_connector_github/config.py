"""Settings and credentials of a GitHub connection."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

Repository = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
]


#: Skipped by default: dependencies, build output, lock files, minified files and binaries.
DEFAULT_EXCLUDE_PATHS = (
    "**/node_modules/**",
    "**/vendor/**",
    "**/dist/**",
    "**/build/**",
    "**/*.lock",
    "**/package-lock.json",
    "**/go.sum",
    "**/*.min.{js,css}",
    "**/*.map",
    "**/*.{png,jpg,jpeg,gif,webp,ico,svg,bmp,tiff,psd}",
    "**/*.{pdf,zip,gz,tgz,tar,7z,jar,war,whl}",
    "**/*.{woff,woff2,ttf,otf,eot}",
    "**/*.{mp3,mp4,mov,avi,wav}",
    "**/*.{exe,dll,so,dylib,bin,class,pyc,wasm}",
)


class GitHubConfig(BaseModel):
    repositories: list[Repository] = Field(
        default_factory=list,
        title="Repositories",
        description="Repositories to import, written as owner/name.",
        examples=[["octocat/hello-world"]],
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only issues, pull requests and comments updated on or after this date. "
            "Leave empty to import the whole history."
        ),
    )
    issues: bool = Field(default=True, title="Issues", description="Import issues.")
    pull_requests: bool = Field(
        default=True, title="Pull requests", description="Import pull requests."
    )
    comments: bool = Field(
        default=True,
        title="Comments",
        description="Import the conversation of the imported issues and pull requests.",
    )
    documentation: bool = Field(
        default=True,
        title="Documentation",
        description=(
            "Import README, CHANGELOG and CONTRIBUTING files, the docs, doc and adr folders, "
            "and every Markdown, MDX, reStructuredText and AsciiDoc file."
        ),
    )
    code: bool = Field(
        default=False,
        title="Source code",
        description=(
            "Import the source files chosen in 'Source code paths'. Off by default: code is "
            "large, changes often and is rarely what people look for in Syna."
        ),
    )
    code_paths: list[str] = Field(
        default_factory=list,
        title="Source code paths",
        description=(
            "Patterns of the source files to import, for example src/**/*.py. "
            "Nothing is imported from code until at least one is given."
        ),
        examples=[["src/**/*.py"]],
    )
    exclude_paths: list[str] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDE_PATHS),
        title="Paths to skip",
        description=(
            "Patterns of the files that are never imported, whatever the other options say. "
            "By default dependencies, build output, lock files, minified files and binaries."
        ),
    )
    releases: bool = Field(
        default=True,
        title="Releases",
        description="Import the published releases, with their notes. Drafts are left out.",
    )
    branch: str = Field(
        default="",
        title="Branch",
        description=(
            "The branch to read files from. Leave empty to use the default branch of each "
            "repository. A repository without a branch of this name is read from its default "
            "branch."
        ),
    )
    private_repositories: Literal["connection_level", "restricted", "skip"] = Field(
        default="connection_level",
        title="Private repositories",
        description=(
            "'connection_level' imports private and internal repositories like the others. "
            "'restricted' stores what they contain at the highest confidentiality level, so "
            "only people allowed to see that level can read it. 'skip' does not import them; "
            "a repository that turns private later is removed."
        ),
    )
    max_file_size_kb: int = Field(
        default=200,
        ge=1,
        title="Largest file",
        description="Files larger than this many kilobytes are not imported.",
    )
    max_files_per_repository: int = Field(
        default=2000,
        ge=1,
        title="Most files per repository",
        description="At most this many files are imported from each repository.",
    )
    api_url: str = Field(
        default="https://api.github.com",
        title="API address",
        description=(
            "Change it only for GitHub Enterprise Server, "
            "for example https://github.example.com/api/v3."
        ),
    )

    @field_validator("code_paths", "exclude_paths")
    @classmethod
    def _clean_patterns(cls, value: list[str]) -> list[str]:
        return [pattern.strip() for pattern in value if pattern.strip()]

    @field_validator("branch")
    @classmethod
    def _clean_branch(cls, value: str) -> str:
        return value.strip().removeprefix("refs/heads/")

    @property
    def imports_files(self) -> bool:
        return self.documentation or (self.code and bool(self.code_paths))

    @field_validator("api_url")
    @classmethod
    def _normalize_api_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("https://", "http://")):
            raise ValueError("must start with https://")
        return value


class GitHubSecrets(BaseModel):
    access_token: SecretStr | None = Field(
        default=None,
        title="Access token",
        description=(
            "A fine-grained personal access token limited to the repositories to import, with "
            "read access to Contents, Issues, Pull requests and Metadata. Add write access to "
            "Issues to create issues and comments from Syna. Optional for public repositories, "
            "but without it GitHub allows only 60 requests per hour."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "The secret entered in the webhook settings on GitHub. "
            "Needed only to receive changes in real time."
        ),
    )
