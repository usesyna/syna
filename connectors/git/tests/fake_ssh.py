"""OpenSSH stand-in for the Git transport tests. Serve a local git-upload-pack."""

import base64
import hashlib
import json
import os
import shlex
import stat
import sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]
opts = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-o")
assert args[args.index("-F") + 1] == "/dev/null"
assert opts["HostName"] in ("10.0.0.7", "10.0.0.8")
probe = "-i" not in args
if opts["HostKeyAlias"] == "[git.internal]:2222":
    assert args[args.index("-p") + 1] == "2222"
    assert args[-2] == "reader@git.internal"
    path = "/team/docs.git"
else:
    assert opts["HostKeyAlias"] == "git.internal"
    assert args[-2] == "git@git.internal"
    path = "team/docs.git"
if probe:
    assert args[-1] == "true"
    assert opts["PreferredAuthentications"] == "none"
    assert opts["StrictHostKeyChecking"] == "accept-new"
    assert not (Path.cwd() / "deploy_key").exists()
else:
    assert shlex.split(args[-1]) == ["git-upload-pack", path]
    assert opts["PreferredAuthentications"] == "publickey"
    assert opts["StrictHostKeyChecking"] == "yes"
    identity = Path(args[args.index("-i") + 1])
    assert stat.S_IMODE(identity.stat().st_mode) == 0o600
    key = identity.read_text()
    assert key == (root / "expected-key").read_text()
    assert all(line not in str([args, dict(os.environ)]) for line in key.splitlines())
assert "SSH_AUTH_SOCK" not in os.environ
known = Path(shlex.split(opts["UserKnownHostsFile"])[0])
assert stat.S_IMODE(known.stat().st_mode) == 0o600
hostkey = (root / "server-key").read_bytes()
blob = base64.b64encode(hostkey).decode()
fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(hostkey).digest()).decode().rstrip("=")
with (root / "calls").open("a") as log:
    print(json.dumps(opts), file=log)
if (root / ("refuse-" + opts["HostName"])).exists():
    print(f"ssh: connect to host {opts['HostName']} port 2222: Connection refused", file=sys.stderr)
    sys.exit(255)
if known.stat().st_size:
    assert opts["StrictHostKeyChecking"] == "yes"
    if known.read_text().split()[2] != blob:
        print("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!", file=sys.stderr)
        print("The fingerprint for the ED25519 key sent by the remote host is", file=sys.stderr)
        print(fingerprint + ".", file=sys.stderr)
        sys.exit(255)
else:
    assert opts["StrictHostKeyChecking"] == "accept-new"
    known.write_text(opts["HostKeyAlias"] + " ssh-ed25519 " + blob + "\n")
if probe:
    print("Permission denied (publickey).", file=sys.stderr)
    sys.exit(255)
if (root / "refuse").exists():
    print("failure: " + key.splitlines()[1], file=sys.stderr)
    sys.exit(1)
os.execvp("git-upload-pack", ["git-upload-pack", str(root / "source")])
