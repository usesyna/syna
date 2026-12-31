#!/usr/bin/env python3
"""Check a parity document without Syna: read this file, then run it.

    pip install cryptography
    python check_parity.py parity.json [--backup BACKUP.zip] [--public-key KEY]
    python check_parity.py parity.json --secret SECRET --content FILE

A parity document says what became of every element of a Confluence or Jira backup once it was
brought into Syna. It comes with a ledger (``parity.ledger.jsonl.gz``, in the same folder), one
line for each element. This script checks, with nothing of Syna:

1. the signature: not one character of the document changed since it was signed;
2. the ledger: it is the one that was signed;
3. the sums: the totals of the document, added up again from the ledger line by line;
4. the exceptions: every line that is not "same" is listed in the document, and no other;
5. the backup, when you give it: it is the file the document speaks of.

What it cannot tell: whose key it is. The document carries the public key it was signed with,
so anybody could sign another one with a key of theirs. Ask whoever gave you the document for
their public key by another way (``syna atlassian key`` prints it) and pass --public-key.

The ledger says of each element what its words were in the source and what they are now, but as a
number made with a secret (``seal``): whoever has only the document cannot try words or names to
see whether they are in it. Who made the import can give you that secret, if you may know what is
in the backup (``syna atlassian key --import ID``): with it, and the words of a page or a file in
FILE, this script tells which elements have exactly those; with the name of a group in it, which
one that is.
"""

import argparse
import base64
import gzip
import hashlib
import hmac
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

FORMAT = "syna-atlassian-parity/1"
# The columns of a line of the ledger.
KIND, SOURCE_ID, PLACE, STATE, CODE, SOURCE, NOW, LOST, ADDED = range(9)
COULD_READ, READ, WIDER, UNSAID = range(9, 13)


def canonical(value: object) -> bytes:
    """The bytes that are signed: keys in order, no spaces, UTF-8."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return text.encode()


def signed_by(envelope: dict) -> str | None:
    """The public key the document is really signed with, or None."""
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(envelope["public_key"]))
        key.verify(base64.b64decode(envelope["signature"]), canonical(envelope["document"]))
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return None
    return envelope["public_key"]


def lines_of(ledger: Path, digest: "hashlib._Hash") -> Iterator[list]:
    with gzip.open(ledger, "rb") as handle:
        for line in handle:
            digest.update(line)
            yield json.loads(line)


def file_digest(path: Path) -> str:
    """The SHA-256 of a file; of a folder, that of the list of its files with theirs."""
    if path.is_dir():
        files = sorted(one.relative_to(path).as_posix() for one in path.rglob("*") if one.is_file())
        listed = "".join(f"{name}\0{file_digest(path / name)}\n" for name in files)
        return hashlib.sha256(listed.encode()).hexdigest()
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def seal(secret: bytes, kind: str, source_id: str, content: str) -> str:
    """What stands in the ledger for the content of an element. The element is in it too: the
    same words on two pages do not look the same to who may read only one of them."""
    said = "\0".join((kind, source_id, content))
    return hmac.new(secret, said.encode(), hashlib.sha256).hexdigest()[:32]


def seal_id(secret: bytes, kind: str, source_id: str) -> str:
    """What stands for the id of an element that is a name, such as that of a group."""
    return seal(secret, kind, source_id, "id")[:16]


def of_words(words: Iterable[str]) -> str:
    return "words " + " ".join(words)


def of_file(sha256: str) -> str:
    return "file " + sha256


def having(ledger: Path, secret: str, content: bytes) -> list[tuple[str, str, str]]:
    """The elements that have exactly this content, as (kind, id, where): a file, the words of a
    text, which are its runs of letters and digits, or a name."""
    key = base64.b64decode(secret)
    text = unicodedata.normalize("NFKC", content.decode(errors="replace"))
    either = (
        of_file(hashlib.sha256(content).hexdigest()),
        of_words(re.findall(r"[^\W_]+", text)),
    )
    found = []
    for line in lines_of(ledger, hashlib.sha256()):
        seals = {seal(key, line[KIND], line[SOURCE_ID], one) for one in either}
        where = [name for name, at in (("the source", SOURCE), ("Syna", NOW)) if line[at] in seals]
        if seal_id(key, line[KIND], text.strip()) == line[SOURCE_ID]:
            where.append("its name")
        if where:
            found.append((line[KIND], line[SOURCE_ID], " and ".join(where)))
    return found


def sums(lines: Iterator[list]) -> tuple[dict, Counter, dict]:
    """What the document says in short, worked out from the lines of the ledger."""
    totals: dict[str, dict[str, int]] = {}
    exceptions: Counter = Counter()
    readers = {"items": 0, "same": 0, "fewer": 0, "wider": 0, "unsaid": 0}
    for line in lines:
        of_kind = totals.setdefault(line[KIND], {"source": 0})
        of_kind["source"] += 1
        of_kind[line[STATE]] = of_kind.get(line[STATE], 0) + 1
        if line[STATE] != "same":
            exceptions[(line[KIND], line[SOURCE_ID], line[STATE], line[CODE])] += 1
        if line[WIDER] is not None:
            readers["items"] += 1
            readers["unsaid"] += line[UNSAID] > 0
            if line[WIDER]:
                readers["wider"] += 1
            elif line[READ] < line[COULD_READ]:
                readers["fewer"] += 1
            else:
                readers["same"] += 1
    return totals, exceptions, readers


def check(
    path: Path, *, public_key: str | None = None, backup: Path | None = None
) -> list[tuple[bool | None, str]]:
    """What was checked and how it went: True, False, or None for what could not be."""
    found: list[tuple[bool | None, str]] = []
    try:
        envelope = json.loads(path.read_bytes())
        document = envelope["document"]
        if document["format"] != FORMAT:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return [(False, f"{path.name} is not a parity document of the kind {FORMAT}")]

    key = signed_by(envelope)
    if key is None:
        return [(False, "the signature is not valid: the document was changed, or never signed")]
    found.append((True, f"the signature is valid, made with the key {key}"))
    if public_key is None:
        found.append((None, "whose key it is: pass --public-key with the one you were given"))
    else:
        found.append((key == public_key.strip(), "the key is the one you were given"))
    if document["signer"]["trial"]:
        found.append((None, "it was signed by a trial installation, whose keys are not secret"))

    ledger = path.with_name(Path(document["ledger"]["file"]).name)
    if not ledger.is_file():
        found.append((None, f"the sums: {ledger.name} is not next to the document"))
    else:
        digest = hashlib.sha256()
        try:
            totals, exceptions, readers = sums(lines_of(ledger, digest))
        except (OSError, EOFError, ValueError, IndexError, TypeError):
            return [*found, (False, f"{ledger.name} cannot be read")]
        same = digest.hexdigest() == document["ledger"]["sha256"]
        found.append((same, f"{ledger.name} is the ledger that was signed"))
        elements = sum(of_kind["source"] for of_kind in totals.values())
        found.append((totals == document["totals"], f"the totals of {elements} elements"))
        listed = Counter(
            (one["kind"], one["id"], one["state"], one["code"]) for one in document["exceptions"]
        )
        found.append(
            (listed == exceptions, f"the {exceptions.total()} elements that are not the same")
        )
        found.append((readers == document["readers"], "the counts of who reads"))

    if backup is None:
        found.append((None, "the backup: pass --backup to check that it is this one"))
    else:
        same = file_digest(backup) == document["source"]["sha256"]
        found.append((same, f"{backup.name} is the backup the document speaks of"))
    return found


def print_out(found: list[tuple[bool | None, str]], document: dict | None = None) -> int:
    marks = {True: "ok      ", False: "WRONG   ", None: "not done"}
    for passed, what in found:
        print(f"{marks[passed]}  {what}")
    wrong = any(passed is False for passed, _ in found)
    if document is not None and not wrong:
        print()
        for kind, totals in sorted(document["totals"].items()):
            states = ", ".join(f"{totals[s]} {s}" for s in sorted(totals) if s != "source")
            print(f"  {kind}: {totals['source']} in the backup: {states}")
        readers = document["readers"]
        print(
            f"  who reads: {readers['items']} items, {readers['wider']} read by somebody who "
            f"could not in the source ({readers['unsaid']} without an admin having said so), "
            f"{readers['fewer']} by fewer people"
        )
        print(f"  {document['whose_rule']}")
        if document.get("other_edition"):
            print(f"  {document['other_edition']}")
        for kind, count in sorted(document["only_here"].items()):
            print(f"  {kind}: {count} more in Syna that the backup does not have")
        for kind, count in sorted(document["elsewhere"].items()):
            print(
                f"  {kind}: {count} of an earlier import could not be compared with what it wrote"
            )
        print(f"  {document['not_checked']}")
    return 1 if wrong else 0


def run(
    path: Path,
    *,
    public_key: str | None = None,
    backup: Path | None = None,
    secret: str | None = None,
    content: Path | None = None,
) -> int:
    """Check a document and print what was found. Returns 1 when something is wrong."""
    try:
        found = check(path, public_key=public_key, backup=backup)
        readable = found[0][0] is not False
        document = json.loads(path.read_bytes())["document"] if readable else None
        wrong = print_out(found, document)
        if wrong or document is None or secret is None or content is None:
            return wrong
        ledger = path.with_name(Path(document["ledger"]["file"]).name)
        elements = having(ledger, secret, content.read_bytes())
    except OSError as error:
        print(f"WRONG     {error.filename} cannot be read")
        return 1
    except ValueError:
        print("WRONG     that is not a secret of an import")
        return 1
    print()
    for kind, id, where in elements:
        print(f"  {kind} {id} has exactly the content of {content.name} in {where}")
    if not elements:
        print(f"  No element has exactly the content of {content.name}")
    return 0


def options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", metavar="document", type=Path)
    parser.add_argument("--backup", type=Path, help="the backup it speaks of")
    parser.add_argument("--public-key", help="the key you were given by whoever signed it")
    parser.add_argument("--secret", help="that of the import, to look for a content you have")
    parser.add_argument(
        "--content", type=Path, metavar="FILE", help="a file, or words, to look for"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a parity document of a Syna import.")
    options(parser)
    args = parser.parse_args(argv)
    return run(**vars(args))


if __name__ == "__main__":
    sys.exit(main())
