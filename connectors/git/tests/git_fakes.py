"""Real repositories in a temporary folder, a Git HTTP server, and testers wired to them."""

import base64
import os
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from syna_connector_git import GitConnector
from syna_connector_git import git as git_module
from syna_connector_sdk import WebhookRequest
from syna_connector_sdk.testing import ConnectorTester, webhook_request

URL = "https://git.example.com/acme/handbook.git"
WEB = "https://git.example.com/acme/handbook"
SECRETS = {"webhook_secret": "hook-s3cret-value"}

_ISOLATED = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "Ada",
    "GIT_AUTHOR_EMAIL": "ada@example.com",
    "GIT_COMMITTER_NAME": "Ada",
    "GIT_COMMITTER_EMAIL": "ada@example.com",
    "LC_ALL": "C",
}


def git(cwd: Path, *args: str, input: bytes | None = None) -> str:
    """Run git for the test itself (building repositories), outside the connector."""
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), **_ISOLATED}
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=env, input=input, capture_output=True, check=True
    )
    return done.stdout.decode().strip()


class SourceRepo:
    """A repository with a working tree, standing for the remote."""

    def __init__(self, path: Path, branch: str = "main") -> None:
        self.path = path
        path.mkdir(parents=True)
        git(path, "init", "--quiet", f"--initial-branch={branch}")

    @property
    def location(self) -> str:
        return f"file://{self.path}"

    def write(self, files: Mapping[str, str | bytes | None]) -> None:
        for name, content in files.items():
            target = self.path / name
            if content is None:
                git(self.path, "rm", "--quiet", "-r", "--", name)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, str):
                content = content.encode()
            target.write_bytes(content)
            git(self.path, "add", "--", name)

    def commit(self, files: Mapping[str, str | bytes | None] = {}, message: str = "Change") -> str:
        self.write(files)
        git(self.path, "commit", "--quiet", "--allow-empty", "-m", message)
        return self.head()

    def head(self) -> str:
        return git(self.path, "rev-parse", "HEAD")

    def switch(self, branch: str, *, create: bool = False) -> None:
        git(self.path, "switch", "--quiet", *(["-c"] if create else []), branch)


def connector(repo: SourceRepo | str, url: str = URL) -> GitConnector:
    location = repo.location if isinstance(repo, SourceRepo) else repo
    return GitConnector(local_remotes={url: location})


def connect(
    repo: SourceRepo | str,
    *,
    secrets: Mapping[str, Any] | None = None,
    url: str = URL,
    **config: Any,
) -> ConnectorTester:
    return ConnectorTester(
        connector(repo, url),
        config={"url": url, **config},
        secrets=dict(SECRETS if secrets is None else secrets),
    )


def push_request(
    branch: str = "main", *, delivery: str = "d-1", secret: str = SECRETS["webhook_secret"]
) -> WebhookRequest:
    return webhook_request(
        {"ref": f"refs/heads/{branch}", "after": "0" * 40},
        headers={"X-GitHub-Event": "push", "X-GitHub-Delivery": delivery},
        secret=secret,
        signature_header="X-Hub-Signature-256",
        signature_prefix="sha256=",
    )


class Recorder:
    """Records every git command the connector starts, with its environment."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self._spawn = git_module._spawn

    async def __call__(self, *argv: str, **kwargs: Any) -> Any:
        self.calls.append((list(argv), dict(kwargs.get("env") or {})))
        return await self._spawn(*argv, **kwargs)

    def commands(self) -> list[str]:
        """The git sub-command of every call, after the -c options."""
        names = []
        for argv, _ in self.calls:
            index = 1
            while argv[index] == "-c":
                index += 2
            names.append(argv[index])
        return names


class GitHttpServer:
    """Smart HTTP Git server (git http-backend) on the loopback address, for tests.

    ``auth`` requires basic authentication; ``delay`` waits before answering; ``throttle``
    sends at most that many bytes per 50 ms. ``/moved/...`` redirects to the same path
    without the prefix.
    """

    def __init__(
        self,
        root: Path,
        *,
        auth: tuple[str, str] | None = None,
        delay: float = 0.0,
        throttle: int | None = None,
    ) -> None:
        self.root = root
        self.auth = auth
        self.delay = delay
        self.throttle = throttle
        self.authorizations: list[str] = []
        self.paths: list[str] = []
        self.bytes_sent = 0
        self.complete_responses = 0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                server._handle(self)

            def do_POST(self) -> None:
                server._handle(self)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}/{path}"

    @contextmanager
    def running(self) -> Iterator["GitHttpServer"]:
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._server.shutdown()
            self._server.server_close()

    def _handle(self, request: BaseHTTPRequestHandler) -> None:
        path, _, query = request.path.partition("?")
        self.paths.append(path)
        if self.delay:
            time.sleep(self.delay)
        if path.startswith("/moved/"):
            request.send_response(301)
            request.send_header("Location", request.path.removeprefix("/moved"))
            request.end_headers()
            return
        if self.auth is not None:
            header = request.headers.get("Authorization", "")
            self.authorizations.append(header)
            expected = base64.b64encode(":".join(self.auth).encode()).decode()
            if header != f"Basic {expected}":
                request.send_response(401)
                request.send_header("WWW-Authenticate", 'Basic realm="git"')
                request.end_headers()
                return
        length = int(request.headers.get("Content-Length") or 0)
        body = request.rfile.read(length) if length else b""
        env = {
            "PATH": os.environ["PATH"],
            **_ISOLATED,
            "GIT_PROJECT_ROOT": str(self.root),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "REQUEST_METHOD": request.command,
            "CONTENT_TYPE": request.headers.get("Content-Type", ""),
            "CONTENT_LENGTH": str(len(body)),
            "HTTP_CONTENT_ENCODING": request.headers.get("Content-Encoding", ""),
            "GIT_PROTOCOL": request.headers.get("Git-Protocol", ""),
            "REMOTE_ADDR": "127.0.0.1",
        }
        done = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True)
        head, _, payload = done.stdout.partition(b"\r\n\r\n")
        status = 200
        headers = []
        for line in head.decode().split("\r\n"):
            name, _, value = line.partition(":")
            if name.lower() == "status":
                status = int(value.strip().split()[0])
            elif name:
                headers.append((name, value.strip()))
        request.send_response(status)
        for name, value in headers:
            request.send_header(name, value)
        request.send_header("Content-Length", str(len(payload)))
        request.end_headers()
        try:
            step = self.throttle or len(payload) or 1
            for start in range(0, len(payload), step):
                request.wfile.write(payload[start : start + step])
                request.wfile.flush()
                self.bytes_sent += min(step, len(payload) - start)
                if self.throttle:
                    time.sleep(0.05)
            self.complete_responses += 1
        except (BrokenPipeError, ConnectionResetError):
            pass
