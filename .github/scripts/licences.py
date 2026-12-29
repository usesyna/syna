"""Stop a dependency whose licence cannot ship with an AGPL-3.0 app.

    uv run --no-sync python .github/scripts/licences.py python
    pnpm --dir frontend licenses list --json | python3 .github/scripts/licences.py node

A licence that is missing or not listed here fails too: read it, then add it.
"""

import json
import re
import sys
from importlib import metadata

ACCEPTED = {
    "0BSD",
    "AGPL-3.0-only",
    "AGPL-3.0-or-later",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "BlueOak-1.0.0",
    "CC-BY-4.0",
    "CC0-1.0",
    "GPL-3.0",
    "GPL-3.0-only",
    "GPL-3.0-or-later",
    "ISC",
    "LGPL-3.0-only",
    "LGPL-3.0-or-later",
    "MIT",
    "MIT-0",
    "MIT-CMU",
    "MPL-2.0",
    "OFL-1.1",
    "PSF-2.0",
    "Python-2.0",
    "Unlicense",
    "Zlib",
}

# Packages whose licence was read by hand, because what they declare is not an expression.
READ = {
    "khroma": "MIT",
    "pypdfium2": "BSD-3-Clause AND Apache-2.0",
}

# What packages without a licence expression write instead.
NAMES = {
    "Apache Software License": "Apache-2.0",
    "BSD License": "BSD-3-Clause",
    "ISC License (ISCL)": "ISC",
    "MIT License": "MIT",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
}


def accepted(expression: str) -> bool:
    """Whether an SPDX expression can be met: any side of OR, every side of AND."""
    tokens = re.findall(r"[()]|[^\s()]+", expression)

    def either() -> bool:
        met = both()
        while tokens and tokens[0].upper() == "OR":
            tokens.pop(0)
            met = both() or met
        return met

    def both() -> bool:
        met = one()
        while tokens and tokens[0].upper() == "AND":
            tokens.pop(0)
            met = one() and met
        return met

    def one() -> bool:
        if not tokens:
            return False
        token = tokens.pop(0)
        if token != "(":
            return token in ACCEPTED
        met = either()
        return bool(tokens) and tokens.pop(0) == ")" and met

    return either() and not tokens


def python_packages() -> dict[str, str]:
    """The licence of each installed package, without the ones of this repository."""
    found = {}
    for package in metadata.distributions():
        about = package.metadata
        name = about["Name"]
        if name == "syna" or name.startswith("syna-connector-"):
            continue
        classifiers = [
            entry.split(" :: ")[-1]
            for entry in about.get_all("Classifier") or []
            if entry.startswith("License :: ")
        ]
        found[name] = (
            about.get("License-Expression")
            or " OR ".join(NAMES.get(entry, entry.replace(" ", "-")) for entry in classifiers)
            or about.get("License")
            or "none"
        )
    return found


def node_packages(listed: str) -> dict[str, str]:
    """The licences as `pnpm licenses list --json` groups them."""
    return {
        package["name"]: licence
        for licence, packages in json.loads(listed).items()
        for package in packages
    }


def main(kind: str) -> int:
    packages = python_packages() if kind == "python" else node_packages(sys.stdin.read())
    if not packages:
        print("::error::No package found: is everything installed?")
        return 1
    refused = {
        name: licence for name, licence in packages.items() if not accepted(READ.get(name, licence))
    }
    for name, licence in sorted(refused.items()):
        print(f"::error::{name}: licence not accepted ({licence.splitlines()[0][:80]})")
    print(f"{len(packages)} packages, {len(refused)} with a licence to look at")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
