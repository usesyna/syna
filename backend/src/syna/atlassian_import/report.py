"""The two documents people read, as one HTML page each: what a backup holds and what an import
would make of it (:func:`analysis`), and what came across, signed (:func:`parity`).

A page asks nothing of the network and runs nothing: it opens from a mail or a USB stick, and
prints. What comes from a backup is written in it as text and never as markup. The words are
in ``report_words``, in English and Italian; a code with no words of its own is shown as it is.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from html import escape
from typing import Any

from syna.atlassian_import.report_words import OF_THE_PRODUCT, code_text, kind_text, t

# Of a long list, what a page shows: the rest is in the JSON beside it.
MAX_ROWS = 500

_STYLE = """
:root{--fg:#17221e;--muted:#44524c;--line:#dde5df;--soft:#f3f6f3;--accent:#b93a1b;
--same:#1e8553;--changed:#c98a0b;--missing:#c22f3f;--altered:#7a2f8f}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--fg);
font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:60rem;margin:0 auto;padding:2.5rem 1.5rem 4rem}
h1{font-size:1.9rem;line-height:1.2;letter-spacing:-.02em;margin:0 0 .5rem}
h2{font-size:1.15rem;margin:2.5rem 0 .6rem}
p{margin:.4rem 0;max-width:44rem}
.muted,small{color:var(--muted)}small{font-size:.85rem}
.lead{font-size:1.1rem;margin:0 0 1.5rem}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:1px;
background:var(--line);border:1px solid var(--line);margin:1.5rem 0}
.facts div{background:#fff;padding:.9rem 1rem}
.facts b{display:block;font-size:1.5rem;line-height:1.2;font-variant-numeric:tabular-nums}
.bar{display:flex;height:.7rem;gap:2px;margin:1rem 0 .4rem}
.bar i{display:block;min-width:3px}
.same{background:var(--same)}.changed{background:var(--changed)}.missing{background:var(--missing)}
.altered,.unreported{background:var(--altered)}
.key span{display:inline-block;margin-right:1.2rem}
.key i{display:inline-block;width:.7rem;height:.7rem;margin-right:.35rem}
table{border-collapse:collapse;width:100%;margin:.6rem 0;font-size:.92rem}
th{text-align:left;font-weight:600;color:var(--muted);border-bottom:1px solid var(--fg)}
.wide{overflow-x:auto}
th,td{padding:.35rem .8rem .35rem 0;vertical-align:top}
td{border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.n{text-align:right;font-variant-numeric:tabular-nums}td.n{white-space:nowrap}
code{font:.85em ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;overflow-wrap:anywhere}
ul{padding-left:1.1rem;margin:.4rem 0;max-width:46rem}li{margin:.25rem 0}
.box{border:1px solid var(--line);background:var(--soft);padding:1rem 1.2rem;margin:1.2rem 0}
.warn{border-color:var(--missing)}
@media (max-width:40rem){main{padding:1.5rem 1rem 3rem}table{font-size:.85rem}
th,td{padding-right:.5rem}}
@page{margin:16mm}
@media print{main{max-width:none;padding:0}h2{break-after:avoid}tr,li{break-inside:avoid}
*{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


# --- Small parts ------------------------------------------------------------


def _page(title: str, language: str, body: Iterable[str]) -> str:
    return (
        f'<!DOCTYPE html>\n<html lang="{escape(language)}">\n<head>\n<meta charset="utf-8">\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">\n"
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(title)}</title>\n<style>{_STYLE}</style>\n</head>\n<body>\n<main>\n"
        + "\n".join(body)
        + "\n</main>\n</body>\n</html>\n"
    )


def _number(value: float, language: str) -> str:
    text = f"{value:,}"
    # Italian writes 1234 and 12.345.
    if language == "it":
        return text.replace(",", ".") if value >= 10_000 else f"{value}"
    return text


def _percent(part: int, total: int, language: str) -> str:
    """Never rounded up to all of it, nor down to nothing."""
    if not total or part == total:
        return "100%" if total else "0%"
    value = min(max(round(100 * part / total, 1), 0.1 if part else 0.0), 99.9)
    text = f"{value:g}%"
    return text.replace(".", ",") if language == "it" else text


def _size(size: int, language: str) -> str:
    value, unit = float(size), "B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            break
        value /= 1024
    text = f"{value:.0f}" if value >= 10 or unit == "B" else f"{value:.1f}"
    return f"{text.replace('.', ',') if language == 'it' else text} {unit}"


def _duration(seconds: float, language: str) -> str:
    if seconds < 90:
        return t("under_two_minutes", language)
    minutes = seconds / 60
    if minutes < 90:
        return t("minutes", language, count=max(2, round(minutes / 5) * 5 or round(minutes)))
    hours = minutes / 60
    return t("hours", language, count=max(2, round(hours)))


def _day(iso: str | None, language: str) -> str:
    if not iso:
        return t("not_said", language)
    at = datetime.fromisoformat(iso)
    return f"{at.day} {t('months', language).split()[at.month - 1]} {at.year}"


def _table(heads: Sequence[str], rows: Iterable[Sequence[Any]], numbers: Iterable[int] = ()) -> str:
    """``rows``: cells of text, escaped here, or of markup when they are :class:`_Html`."""
    right = set(numbers)

    def cells(tag: str, row: Sequence[Any]) -> str:
        return "".join(
            f"<{tag}{' class=n' if at in right else ''}>{_cell(value)}</{tag}>"
            for at, value in enumerate(row)
        )

    body = "\n".join(f"<tr>{cells('td', row)}</tr>" for row in rows)
    return (
        f"<div class=wide><table><thead><tr>{cells('th', heads)}</tr></thead>\n"
        f"<tbody>\n{body}\n</tbody></table></div>"
        if body
        else ""
    )


class _Html(str):
    __slots__ = ()


def _cell(value: Any) -> str:
    return value if isinstance(value, _Html) else escape("" if value is None else str(value))


def _p(text: str, name: str = "") -> str:
    return f"<p{f' class={chr(34)}{name}{chr(34)}' if name else ''}>{escape(text)}</p>"


def _h2(text: str) -> str:
    return f"<h2>{escape(text)}</h2>"


def _list(items: Iterable[str]) -> str:
    found = "".join(f"<li>{escape(item)}</li>" for item in items)
    return f"<ul>{found}</ul>" if found else ""


def _facts(facts: Iterable[tuple[str, str]]) -> str:
    return (
        '<div class="facts">'
        + "".join(f"<div><b>{escape(big)}</b>{escape(small)}</div>" for big, small in facts)
        + "</div>"
    )


_STATES = ("same", "changed", "missing", "altered", "unreported")


def _bar(counts: Mapping[str, int], language: str) -> str:
    there = [(state, counts[state]) for state in _STATES if counts.get(state)]
    if not there:
        return ""
    strips = "".join(f'<i class="{state}" style="flex:{count} 0 0"></i>' for state, count in there)
    key = "".join(
        f'<span><i class="{state}"></i>{escape(t(state, language))}: '
        f"{_number(count, language)}</span>"
        for state, count in there
    )
    return f'<div class="bar">{strips}</div><p class="key">{key}</p>'


def _sum(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for row in rows:
        for state in _STATES:
            if row.get(state):
                total[state] = total.get(state, 0) + row[state]
    return total


# --- Before: what a backup holds --------------------------------------------


def _left_out(lost: Sequence[Mapping[str, Any]], language: str) -> str:
    kept = [one for one in lost if one["code"] in OF_THE_PRODUCT]
    if len(kept) < 2:
        kept = []
    rows = [
        [code_text(one["code"], language), _number(one["count"], language)]
        for one in lost
        if one not in kept
    ]
    if kept:
        words = t("of_the_product", language, count=_number(len(kept), language))
        rows.append([words, _number(sum(one["count"] for one in kept), language)])
    return _table([t(h, language) for h in ("element", "how_many")], rows, [1])


def _attention(listed: Iterable[Mapping[str, Any]], language: str) -> list[str]:
    return [
        t(
            f"attention_{one['code']}",
            language,
            count=_number(one["count"], language),
            **one.get("with", {}),
        )
        for one in listed
    ]


def analysis(found: Mapping[str, Any], language: str = "en") -> str:
    """The page of ``analysis.analyse``. No title of a page and no word of one is in it."""

    def n(value: float) -> str:
        return _number(value, language)

    source, people, places = found["source"], found["people"], found["places"]
    product = {"confluence": "Confluence", "jira": "Jira"}[source["product"]]
    total = _sum(found["elements"])
    everything = sum(total.values())
    body = [
        f"<h1>{escape(t('analysis_title', language, product=product))}</h1>",
        _p(
            t(
                "analysis_lead",
                language,
                share=_percent(total.get("same", 0), everything, language),
                total=n(everything),
                changed=n(total.get("changed", 0)),
                missing=n(total.get("missing", 0)),
            ),
            "lead",
        ),
        _bar(total, language),
        _facts(
            [
                (n(places["count"]), t(f"places_{source['product']}", language)),
                (n(people["active"]), t("people_active", language)),
                (_duration(found["time"]["seconds"], language), t("time_fact", language)),
                (_size(found["disk"]["total"], language), t("disk_fact", language)),
            ]
        ),
    ]
    attention = _attention(found["attention"], language)
    body += [_h2(t("attention", language)), _list(attention) or _p(t("attention_none", language))]

    body += [
        _h2(t("elements", language)),
        _table(
            [t(h, language) for h in ("element", "in_backup", "same", "changed", "missing")],
            [
                [
                    kind_text(one["kind"], language),
                    n(sum(one.get(state, 0) for state in _STATES)),
                    *(n(one.get(state, 0)) for state in ("same", "changed", "missing")),
                ]
                for one in found["elements"]
            ],
            range(1, 5),
        ),
    ]
    if found["reasons"]:
        body += [
            _h2(t("reasons", language)),
            _table(
                [t(h, language) for h in ("element", "what_happens", "how_many")],
                [
                    [
                        kind_text(one["kind"], language),
                        code_text(one["code"], language),
                        n(one["count"]),
                    ]
                    for one in found["reasons"][:MAX_ROWS]
                ],
                [2],
            ),
        ]
    if found["left_out"]:
        body += [_h2(t("left_out", language)), _p(t("left_out_note", language), "muted")]
        body.append(_left_out(found["left_out"], language))
    body += _readers(found["readers"], language)
    if found.get("macros"):
        body += [
            _h2(t("macros", language)),
            _p(t("macros_note", language), "muted"),
            _table(
                [t(h, language) for h in ("macro", "app", "same", "changed", "missing")],
                [
                    [
                        one["name"],
                        one["app"] or ("Confluence" if one["known"] else t("unknown", language)),
                        *(n(one.get(state, 0)) for state in ("same", "changed", "missing")),
                    ]
                    for one in found["macros"][:MAX_ROWS]
                ],
                range(2, 5),
            ),
        ]
    if found.get("fields"):
        body += [
            _h2(t("fields", language)),
            _table(
                [t(h, language) for h in ("field", "type", "becomes")],
                [
                    [one["name"], one["type"].rpartition(":")[2], _outcome(one, language)]
                    for one in found["fields"][:MAX_ROWS]
                ],
            ),
        ]
    if found.get("rules"):
        body += [
            _h2(t("rules", language)),
            _table(
                [t(h, language) for h in ("rule", "how_many", "becomes")],
                [
                    [one["name"], n(one["count"]), _outcome(one, language)]
                    for one in found["rules"][:MAX_ROWS]
                ],
                [1],
            ),
        ]
    if found.get("automation"):
        body += _automation(found["automation"], language)
    if found.get("apps"):
        body += [
            _h2(t("apps", language)),
            _p(t("apps_note", language), "muted"),
            _table(
                [t(h, language) for h in ("app", "version")],
                [[one["name"], one["version"]] for one in found["apps"][:MAX_ROWS]],
            ),
        ]
    body += _time(found, language)
    if found.get("cost"):
        body += _cost(found["cost"], language)
    body += [
        _h2(t("how_made", language)),
        _p(t("how_made_text", language, version=found["version"])),
        _p(
            t(
                "how_read"
                if found["read"]["converted"] < found["read"]["texts"]
                else "how_read_all",
                language,
                converted=n(found["read"]["converted"]),
                texts=n(found["read"]["texts"]),
            )
        ),
        _p(
            t(
                "made_from",
                language,
                file=source["file"],
                size=_size(source["size"], language),
                product=product,
                version=source["product_version"] or "?",
                taken=_day(source["taken_at"], language),
                made=_day(found["made_at"], language),
            ),
            "muted",
        ),
    ]
    return _page(t("analysis_title", language, product=product), language, body)


def analysis_text(found: Mapping[str, Any], language: str = "en") -> str:
    """The analysis in a few lines, for a terminal."""

    def n(value: float) -> str:
        return _number(value, language)

    total = _sum(found["elements"])
    everything = sum(total.values())
    lines = [
        t(
            "analysis_lead",
            language,
            share=_percent(total.get("same", 0), everything, language),
            total=n(everything),
            changed=n(total.get("changed", 0)),
            missing=n(total.get("missing", 0)),
        ),
        "",
        counts_text({one["kind"]: one for one in found["elements"]}, language),
        "",
        f"{_duration(found['time']['seconds'], language)} {t('time_fact', language)}, "
        f"{_size(found['disk']['total'], language)} {t('disk_fact', language)}",
    ]
    lines += [f"- {words}" for words in _attention(found["attention"], language)]
    return "\n".join(lines)


def counts_text(counts: Mapping[str, Mapping[str, Any]], language: str = "en") -> str:
    """A table of the elements by kind and state, for a terminal."""
    states = ("same", "changed", "missing")
    rows = [[t("element", language), *(t(state, language) for state in states)]]
    for kind, of_kind in counts.items():
        numbers = (_number(of_kind.get(state, 0), language) for state in states)
        rows.append([kind_text(kind, language), *numbers])
    widths = [max(len(row[at]) for row in rows) for at in range(len(rows[0]))]
    return "\n".join(
        "  ".join(
            cell.rjust(width) if at else cell.ljust(width)
            for at, (cell, width) in enumerate(zip(row, widths, strict=True))
        )
        for row in rows
    )


def _outcome(one: Mapping[str, Any], language: str) -> str:
    """What something becomes, and why it is not the same when it is not."""
    into = t(f"into_{one['into']}", language) if one.get("into") else None
    why = code_text(one["code"], language) if one.get("code") else None
    return ": ".join(filter(None, (into, why))) or t(one["state"], language)


def _readers(readers: Mapping[str, Any], language: str) -> list[str]:
    body = [_h2(t("readers", language)), _p(t("readers_rule", language))]
    body.append(
        _table(
            [t(h, language) for h in ("why_fewer", "people", "how_many_items")],
            [
                [
                    code_text(one["code"], language),
                    _number(one["people"], language) if one.get("people") is not None else "",
                    _number(one["items"], language) if one.get("items") is not None else "",
                ]
                for one in readers["fewer"]
            ],
            [1, 2],
        )
        or _p(t("readers_none", language))
    )
    if readers.get("everybody"):
        count = _number(readers["everybody"], language)
        body.append(_p(t("readers_everybody", language, count=count)))
    if readers["restricted"]:
        body.append(
            _p(t("readers_restricted", language, count=_number(readers["restricted"], language)))
        )
    return body


def _automation(found: Mapping[str, Any], language: str) -> list[str]:
    if not found["rules"] and not found["scripts"]:
        return []
    body = [_h2(t("automation", language))]
    if found["rules"]:
        count, ready = (_number(found[key], language) for key in ("rules", "ready"))
        body += [
            _p(t("automation_rules", language, count=count, ready=ready)),
            _table(
                [t(h, language) for h in ("rule", "state", "becomes")],
                [
                    [
                        one["name"],
                        t("on" if one["on"] else "off", language),
                        t("by_hand", language)
                        if one["ready"]
                        else ": ".join(
                            (t("no_equal", language), ", ".join(one.get("stopped_by", ["?"])))
                        ),
                    ]
                    for one in found["list"][:MAX_ROWS]
                ],
            ),
            _table(
                [t(h, language) for h in ("part", "how_many", "becomes")],
                [
                    [one["type"], _number(one["count"], language), _outcome(one, language)]
                    for one in found["parts"][:MAX_ROWS]
                ],
                [1],
            ),
        ]
    if found["scripts"]:
        body += [
            _p(t("automation_scripts", language, count=_number(found["scripts"], language))),
            _table(
                [t(h, language) for h in ("script", "where")],
                [
                    [one["name"], t(f"script_{one['place']}", language)]
                    for one in found["script_list"][:MAX_ROWS]
                ],
            ),
        ]
    return body


def _time(found: Mapping[str, Any], language: str) -> list[str]:
    time, disk = found["time"], found["disk"]
    return [
        _h2(t("time", language)),
        _p(
            t(
                "time_text",
                language,
                time=_duration(time["seconds"], language),
                machine=time["measured_on"],
            )
        ),
        _p(
            t(
                "disk_text",
                language,
                total=_size(disk["total"], language),
                files=_size(disk["files"], language),
                database=_size(disk["database"], language),
                work=_size(disk["work"], language),
            )
        ),
    ]


def _money(amount: float, currency: str, language: str) -> str:
    return f"{_number(round(amount), language)} {currency}"


def _cost(cost: Mapping[str, Any], language: str) -> list[str]:
    currency, today = cost["currency"], cost["today"]

    def tier(one: Mapping[str, Any]) -> str:
        if not one["listed"]:
            return t("your_price", language)
        if not one["tier"]:
            return t("unlimited_users", language)
        return t("up_to_users", language, count=_number(one["tier"], language))

    said = "cost_users_said" if cost["users_said"] else "cost_users_counted"
    body = [
        _h2(t("cost", language)),
        _p(t(said, language, count=_number(cost["users"], language))),
        _table(
            [t(h, language) for h in ("product", "tier", "yearly")],
            [
                [today["product"], tier(today), _money(today["yearly"], currency, language)],
                ["Syna", t("syna_licence", language), _money(0, currency, language)],
            ],
            [2],
        ),
    ]
    if other := cost["other"]:
        yearly = _money(other["yearly"], currency, language)
        body.append(_p(t("cost_other", language, product=other["product"], yearly=yearly)))
    if cost["syna_yearly"] is None:
        body.append(_p(t("cost_not_counted", language)))
    else:
        yours, difference = cost["syna_yearly"], today["yearly"] - cost["syna_yearly"]
        body.append(
            _p(
                t(
                    "cost_with_yours",
                    language,
                    yours=_money(yours, currency, language),
                    difference=_money(difference, currency, language),
                )
            )
        )
    if cost.get("source"):
        valid, read = _day(cost["valid_from"], language), _day(cost["read_on"], language)
        source = t("cost_source", language, source=cost["source"], valid=valid, read=read)
        body.append(_p(source, "muted"))
    body.append(_p(t("cost_end", language), "muted"))
    return body


# --- After: the parity document ---------------------------------------------


def parity(envelope: Mapping[str, Any]) -> str:
    """The page of a signed document, in the language written in it."""
    document = envelope["document"]
    language = document["language"]

    def n(value: float) -> str:
        return _number(value, language)

    source, readers = document["source"], document["readers"]
    opened = sum(place["opened"] for place in source["places"])
    product = {"confluence": "Confluence", "jira": "Jira"}[source["product"]]
    total = _sum(document["totals"].values())
    everything = sum(total.values())
    off = total.get("altered", 0) + total.get("unreported", 0)
    title = t("parity_title", language, product=product)
    who = [
        [t("customer", language), document["customer"]],
        [t("integrator", language), document["integrator"]],
        [t("made_on", language), _day(document["made_at"], language)],
        [t("source_site", language), source["site"]],
        [t("backup", language), f"{source['file']}, {_size(source['size'], language)}"],
        [t("backup_taken", language), _day(source["taken_at"], language)],
        [t("backup_digest", language), _Html(f"<code>{escape(source['sha256'])}</code>")],
        [
            t("made_with", language),
            f"Syna {document['signer']['version']}, {document['signer']['address']}",
        ],
    ]
    body = [
        f"<h1>{escape(title)}</h1>",
        _p(
            t(
                "parity_lead",
                language,
                share=_percent(total.get("same", 0), everything, language),
                total=n(everything),
                changed=n(total.get("changed", 0)),
                missing=n(total.get("missing", 0)),
            ),
            "lead",
        ),
        _bar(total, language),
        _p(t("parity_off" if off else "parity_off_none", language, count=n(off))),
        _p(document["not_checked"], "muted"),
        _facts(
            [
                (n(readers["wider"]), t("readers_wider", language)),
                *([(n(readers["unsaid"]), t("readers_unsaid", language))] if opened else []),
                (n(readers["fewer"]), t("readers_fewer", language)),
                (n(document["words"]["lost"]), t("words_lost", language)),
                (n(everything - total.get("same", 0)), t("listed_below", language)),
            ]
        ),
        _p(document["whose_rule"], "muted"),
        _p(document["other_edition"]) if document.get("other_edition") else "",
        _table(["", ""], [row for row in who if row[1]]).replace(
            "<thead><tr><th></th><th></th></tr></thead>\n", ""
        ),
    ]
    if document["signer"]["trial"]:
        body.append(f'<div class="box warn">{_p(t("trial", language))}</div>')
    for name in ("only_here", "elsewhere"):
        if document[name]:
            what = ", ".join(
                f"{kind_text(kind, language).lower()} {n(count)}"
                for kind, count in sorted(document[name].items())
            )
            body.append(f'<div class="box warn">{_p(t(name, language, what=what))}</div>')
    unplaced = [
        one["count"] for one in document["left_out"] if one["code"] == "restriction.unknown_page"
    ]
    if unplaced:
        text = t("restriction_unknown", language, count=n(sum(unplaced)))
        body.append(f'<div class="box warn">{_p(text)}</div>')
    if opened:
        body.append(f'<div class="box">{_p(t("opened", language, count=n(opened)))}</div>')
    if matched := source["groups_matched"]:
        body.append(f'<div class="box">{_p(t("groups_matched", language, count=n(matched)))}</div>')
    named = sum(place["admins_see_name"] > 0 for place in source["places"])
    if named:
        body.append(_p(t("admins_see_name", language, count=n(named))))
    states = [state for state in _STATES if total.get(state)]
    body += [
        _h2(t("elements", language)),
        _table(
            [t("element", language), t("in_backup", language), *(t(s, language) for s in states)],
            [
                [
                    kind_text(kind, language) + ("" if kind in document["recounted"] else " *"),
                    n(counts["source"]),
                    *(n(counts.get(state, 0)) for state in states),
                ]
                for kind, counts in sorted(document["totals"].items())
            ],
            range(1, 2 + len(states)),
        ),
        _p(t("recounted_note", language), "muted"),
        _h2(t("states", language)),
        _list(f"{t(state, language)}: {t(f'{state}_means', language)}" for state in _STATES),
    ]
    if document["left_out"]:
        body += [_h2(t("left_out", language)), _p(t("left_out_note", language), "muted")]
        body.append(_left_out(document["left_out"], language))
    body += _exceptions(document["exceptions"], source, language)
    body += [
        _h2(t("signature", language)),
        _p(t("signature_text", language)),
        _table(
            ["", ""],
            [
                [
                    t("public_key", language),
                    _Html(f"<code>{escape(envelope['public_key'])}</code>"),
                ],
                [t("signature", language), _Html(f"<code>{escape(envelope['signature'])}</code>")],
            ],
        ).replace("<thead><tr><th></th><th></th></tr></thead>\n", ""),
        "<p><code>python check_parity.py parity.json --backup "
        f"{escape(source['file'])} --public-key {escape(t('key_word', language))}</code></p>",
        _h2(t("limits", language)),
        _list(t("limits_text", language).split("\n")),
    ]
    return _page(title, language, body)


def _exceptions(
    exceptions: Sequence[Mapping[str, Any]], source: Mapping[str, Any], language: str
) -> list[str]:
    if not exceptions:
        return []
    groups: dict[tuple[str, str, str], int] = {}
    for one in exceptions:
        key = (one["state"], one["kind"], one["code"] or "")
        groups[key] = groups.get(key, 0) + 1
    order = {state: at for at, state in enumerate(("altered", "unreported", "missing", "changed"))}
    ranked = sorted(groups.items(), key=lambda item: (order[item[0][0]], -item[1], item[0]))
    body = [
        _h2(t("exceptions", language)),
        _table(
            [t(h, language) for h in ("state", "element", "why", "how_many")],
            [
                [
                    t(state, language),
                    kind_text(kind, language),
                    code_text(code, language),
                    _number(count, language),
                ]
                for (state, kind, code), count in ranked
            ],
            [3],
        ),
    ]
    shown = sorted(exceptions, key=lambda one: order[one["state"]])[:MAX_ROWS]
    body += [
        _h2(t("one_by_one", language)),
        _table(
            [t(h, language) for h in ("element", "id_in_source", "state", "why")],
            [
                [
                    kind_text(one["kind"], language),
                    one["id"],
                    t(one["state"], language),
                    ", ".join(
                        code_text(code, language)
                        for code in (one["code"], *one.get("detail", {}).get("also", []))
                        if code
                    ),
                ]
                for one in shown
            ],
        ),
    ]
    if len(exceptions) > MAX_ROWS:
        rest = _number(len(exceptions) - MAX_ROWS, language)
        body.append(_p(t("rest_in_json", language, count=rest)))
    return body


__all__ = ["analysis", "parity"]
