import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from test_shards import ROOT, test_files

SCRIPTS = ROOT / ".github" / "scripts"


class CITests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.bin = self.directory / "bin"
        self.bin.mkdir()
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "RUNNER_TEMP": str(self.directory),
            "SYNA_TEST_DATABASE": "syna_test_ci",
        }

    def fake(self, name: str, body: str) -> None:
        executable = self.bin / name
        executable.write_text(f"#!{sys.executable}\n{textwrap.dedent(body).lstrip()}")
        executable.chmod(0o755)

    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=30
        )

    def fake_uv(self) -> None:
        self.fake(
            "uv",
            """
            import json
            import os
            import sys
            from pathlib import Path

            out = Path(os.environ["RUNNER_TEMP"])
            args = sys.argv[1:]
            if args == ["sync", "--locked"]:
                (out / "synced").touch()
                raise SystemExit(0)

            db = os.environ["SYNA_TEST_DATABASE"]
            (out / f"{db}.json").write_text(json.dumps({
                "args": args,
                "cwd": Path.cwd().name,
                "storage": os.environ["SYNA_STORAGE_DIR"],
            }))
            raise SystemExit(int(db == os.environ.get("FAILED_TEST_DATABASE")))
            """,
        )

    def test_main_ci_base_requires_a_successful_ancestor(self) -> None:
        base = "a" * 40
        output = self.directory / "output"
        self.env.update(GITHUB_REPOSITORY="owner/syna", GITHUB_OUTPUT=str(output))
        self.fake(
            "gh",
            """
            import os
            import sys

            endpoint = "repos/owner/syna/actions/workflows/ci.yml/runs"
            query = "branch=main&event=push&status=success&per_page=1"
            assert sys.argv[1:] == [
                "api", f"{endpoint}?{query}", "--jq", ".workflow_runs[0].head_sha",
            ]
            print(os.environ["SUCCESSFUL_SHA"])
            raise SystemExit(int(os.environ["LOOKUP_STATUS"]))
            """,
        )
        self.fake(
            "git",
            """
            import os
            import sys

            sha = os.environ["SUCCESSFUL_SHA"]
            assert sys.argv[1:] == ["merge-base", "--is-ancestor", sha, "HEAD"]
            raise SystemExit(int(os.environ["ANCESTOR_STATUS"]))
            """,
        )
        for case, sha, lookup_status, ancestor_status in (
            ("successful ancestor", base, "0", "0"),
            ("no successful run", "", "0", "0"),
            ("diverged history", base, "0", "1"),
            ("unknown commit", base, "0", "128"),
            ("lookup failed", base, "1", "0"),
        ):
            with self.subTest(case=case):
                output.write_text("")
                self.env.update(
                    SUCCESSFUL_SHA=sha, LOOKUP_STATUS=lookup_status, ANCESTOR_STATUS=ancestor_status
                )
                result = self.invoke(str(SCRIPTS / "last_successful_ci.sh"))
                assert result.returncode == 0, result.stdout + result.stderr
                expected = f"sha={base}\n" if case == "successful ancestor" else ""
                assert output.read_text() == expected

    def test_main_skips_only_the_tests_its_pull_request_passed_with_the_same_files(self) -> None:
        base, commit, head, tree = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
        output = self.directory / "output"
        self.env.update(
            GITHUB_REPOSITORY="owner/syna", GITHUB_SHA=commit, GITHUB_OUTPUT=str(output)
        )
        self.fake(
            "gh",
            """
            import os
            import sys

            assert sys.argv[1] == "api"
            path = sys.argv[2].removeprefix("repos/owner/syna/")
            head = "c" * 40
            step, answer = {
                f"commits/{'b' * 40}/pulls": ("pull", os.environ["HEAD_SHA"]),
                f"git/commits/{head}": ("tree", os.environ["HEAD_TREE"]),
                "actions/workflows/ci.yml/runs?event=pull_request"
                f"&head_sha={head}&status=success&per_page=1": ("runs", os.environ["PASSED"]),
            }[path]
            print(answer)
            raise SystemExit(int(step == os.environ["FAILED_LOOKUP"]))
            """,
        )
        self.fake(
            "git",
            """
            import os
            import sys

            assert sys.argv[1] == "rev-parse"
            print({"HEAD^": os.environ["PARENT"], "HEAD^{tree}": "d" * 40}[sys.argv[2]])
            """,
        )
        same = {
            "PARENT": base,
            "HEAD_SHA": head,
            "HEAD_TREE": tree,
            "PASSED": "1",
            "FAILED_LOOKUP": "",
        }
        for case, change, checked in (
            ("same files", {}, base),
            ("no checked commit", {}, ""),
            ("the commit before did not pass", {"PARENT": "e" * 40}, base),
            ("not from a pull request", {"HEAD_SHA": ""}, base),
            ("main had changed", {"HEAD_TREE": "e" * 40}, base),
            ("the pull request did not pass", {"PASSED": "0"}, base),
            ("pull request lookup failed", {"FAILED_LOOKUP": "pull"}, base),
            ("files lookup failed", {"FAILED_LOOKUP": "tree"}, base),
            ("checks lookup failed", {"FAILED_LOOKUP": "runs"}, base),
        ):
            with self.subTest(case=case):
                output.write_text("")
                self.env.update(same | change)
                result = self.invoke(str(SCRIPTS / "already_tested.sh"), checked)
                assert result.returncode == 0, result.stdout + result.stderr
                expected = "tested=true\n" if case == "same files" else ""
                assert output.read_text() == expected

    def test_make_test_syncs_and_partitions_files_across_isolated_workers(self) -> None:
        self.fake_uv()
        result = self.invoke("make", "test", "TEST_PROCESSES=2")
        assert result.returncode == 0, result.stdout + result.stderr
        assert (self.directory / "synced").is_file()

        files = []
        for part in (1, 2):
            call = json.loads((self.directory / f"syna_test_ci_{part}.json").read_text())
            assert call["cwd"] == "backend"
            assert call["storage"] == str(self.directory / f"storage-{part}")
            assert call["args"][:3] == ["run", "--no-sync", "pytest"]
            assert f"--junitxml={self.directory}/junit-{part}.xml" in call["args"]
            assert (self.directory / f"backend-{part}.log").is_file()
            files.extend(arg for arg in call["args"] if arg.startswith("tests/"))
        assert sorted(files) == test_files("backend")

    def test_split_failure_stops_the_job_before_any_worker_starts(self) -> None:
        self.fake_uv()
        self.fake(
            "python3",
            """
            import sys

            if sys.argv[-1] == "2":
                raise SystemExit("could not split tests")
            print("tests/test_auth.py")
            """,
        )
        result = self.invoke(str(SCRIPTS / "run_shard.sh"), "backend", "1", "1", "2")
        assert result.returncode != 0
        assert "could not split tests" in result.stderr
        assert not list(self.directory.glob("syna_test_ci_*.json"))

    def test_any_worker_failure_fails_the_job(self) -> None:
        self.fake_uv()
        self.env["FAILED_TEST_DATABASE"] = "syna_test_ci_2"
        result = self.invoke(str(SCRIPTS / "run_shard.sh"), "backend", "1", "1", "2")
        assert result.returncode != 0
        assert "Process 2 of this job failed" in result.stdout
        assert (self.directory / "syna_test_ci_1.json").is_file()

    def test_web_smoke_reads_large_responses_and_checks_the_entry_script(self) -> None:
        self.fake(
            "docker",
            """
            import os
            import sys

            args = sys.argv[1:]
            if args[0] == "inspect":
                print("running healthy")
            elif args[0] == "exec":
                if args[2] == "id":
                    print(10001)
                elif args[-1].endswith("/api/v1/health"):
                    raise SystemExit("HTTP/1.1 502 Bad Gateway")
                elif args[-1].endswith("/assets/entry.js"):
                    raise SystemExit(int(os.environ.get("MISSING_SCRIPT", "0")))
                elif args[-1].endswith("/assets/other.js"):
                    raise SystemExit("unexpected script")
                else:
                    print('<div id="root"></div>')
                    print(
                        '<script src="/assets/entry.js"></script>'
                        '<script src="/assets/other.js"></script>'
                    )
                    print(" " * 1_000_000)
            """,
        )
        command = (str(SCRIPTS / "smoke_image.sh"), "web", "test-image")
        success = self.invoke(*command)
        assert success.returncode == 0, success.stdout + success.stderr

        self.env["MISSING_SCRIPT"] = "1"
        failure = self.invoke(*command)
        assert failure.returncode != 0
        assert "the app's script is not served" in failure.stderr

    def test_the_notes_of_a_release_come_from_the_changelog(self) -> None:
        script = str(SCRIPTS / "release_notes.sh")
        release = self.invoke(script, "0.1.0")
        assert "First public release" in release.stdout
        assert "## Unreleased" not in release.stdout
        assert self.invoke(script, "0.1.0-rc.1").stdout == release.stdout
        assert self.invoke(script, "99.0.0").returncode == 1

    def test_release_files_carry_the_version_and_no_empty_secret(self) -> None:
        script = str(SCRIPTS / "release_files.sh")
        result = self.invoke(script, "1.2.3", str(self.directory / "release"))
        assert result.returncode == 0, result.stderr
        settings = (self.directory / "release" / "example.env").read_text().splitlines()
        assert "SYNA_VERSION=1.2.3" in settings
        assert "SYNA_SECRET_KEY=" not in settings
        assert "POSTGRES_PASSWORD=" not in settings
        stack = (self.directory / "release" / "docker-compose.yml").read_text()
        assert ".env.production" not in stack
        assert not any("make setup-token" in line for line in settings)
        assert self.invoke(script, "latest", str(self.directory)).returncode == 2
        assert self.invoke(script, "1.2.3-beta-test.1", str(self.directory)).returncode == 0
