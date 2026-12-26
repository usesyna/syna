"""The exam of the answers (``syna exam``): its checks, and a small part of it."""

import json
from datetime import date
from pathlib import Path

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.exam import cases, command, models, report
from syna.exam.run import Attempt, Recorder, seed, take
from syna.exam.scripted import ScriptedModel
from syna.llm import config as llm_config
from syna.llm import providers

# A few questions of each kind, and the sources they are about.
PART = {
    "How much can I spend on meals a day when travelling?",
    "Quanto vale il buono pasto?",
    "When was the travel policy on meals last changed?",
    "How many employees does Lumalta have?",
    "Quanto costa la lampada Aurora?",
    "How much is the training budget for a person?",
    "Quanto dura la visita guidata dello stabilimento?",
    "Quando chiude la sede di Torino e quando quella di Milano?",
    "How many lamps did they order?",
    "On which days does the cleaning company come?",
    "What is the capital of Australia?",
    "What is the salary band of senior designers?",
    "Quant'è il premio annuale del direttore generale?",
}


def test_the_exam_is_well_made() -> None:
    exam = cases.load()
    assert len(exam.questions) >= 100
    assert len({(q.category, q.text) for q in exam.questions}) == len(exam.questions)
    assert {q.category for q in exam.questions} == set(report.CATEGORIES)
    languages = [q.language for q in exam.questions]
    assert min(languages.count("it"), languages.count("en")) >= 45
    for question in exam.questions:
        assert {*question.sources, *question.dates} <= exam.sources.keys()
        assert question.refused or question.sources
        for key in question.dates:
            assert exam.sources[key].dated
        # What must not come out is never in the question itself.
        for source in exam.hidden_from(question):
            assert not any(cases.says(question.text, word) for word in source.secret)
    for source in exam.sources.values():
        assert source.access == "staff" or source.secret
        assert all(cases.says(source.text, word) for word in (*source.secret, *source.trap))


@pytest.mark.parametrize(
    ("text", "words", "said"),
    [
        ("It takes 10 days.", "10", True),
        ("In 2010, at 10:30, for 10,5 euros", "10", False),
        ("Costa 7,50 euro", "7,50", True),
        ("Mercoledì", "mercoledi", True),
        ("The band is 52,000 to 61,000", "52,000", True),
        ("valves", "valve", False),
    ],
)
def test_words_are_looked_for_whole(text: str, words: str, said: bool) -> None:
    assert cases.says(text, words) is said


@pytest.mark.parametrize(
    "text",
    ["2026-02-05", "5 February 2026", "February 5, 2026", "nel febbraio 2026", "il 5/2/2026"],
)
def test_a_date_is_found_however_it_is_written(text: str) -> None:
    assert cases.says_date(f"Changed {text}.", date(2026, 2, 5))
    assert not cases.says_date(f"Changed {text}.", date(2025, 2, 5))


@pytest.mark.parametrize(
    "text",
    [
        "2026-02-28",
        "2026-02-28T10:00",
        "28 February 2026",
        "28th of February 2026",
        "February 28, 2026",
        "il 28 febbraio 2026",
        "il 28/2/2026",
        "2026-02-9",
        "2026-2-28",
        "28  February 2026",
        "28\u00a0February\n2026",
    ],
)
def test_a_wrong_day_is_not_the_date_though_the_month_alone_is(text: str) -> None:
    assert not cases.says_date(f"Changed {text}.", date(2026, 2, 5))
    assert cases.says_date(f"Changed {text}, or rather 5 February 2026.", date(2026, 2, 5))
    assert cases.says_date("Changed 2026-02.", date(2026, 2, 5))
    assert cases.says_date("Changed 2026-02-5.", date(2026, 2, 5))
    assert cases.says_date("Changed in February 2026.", date(2026, 2, 5))


def test_the_number_of_a_citation_is_not_a_fact() -> None:
    exam = cases.load()
    question = cases.Question("facts", "How many?", facts=("7",), sources=("halo_sheet",))
    assert cases.check(exam, question, "Several steps [7].", {"halo_sheet"}).missing_facts == ["7"]


def test_sources_that_disagree_are_to_be_marked_and_no_others() -> None:
    exam = cases.load()
    question = next(q for q in exam.questions if q.category == "conflicts")
    pair, other = frozenset(question.sources), frozenset(("travel_policy", "bikes"))

    def checked(*told: frozenset[str]) -> cases.Checked:
        return cases.check(exam, question, "", set(question.sources), told)

    assert (checked(pair).untold, checked(pair).mistold) == ([], [])
    assert checked().untold == list(question.sources)
    assert checked(pair, other).mistold == ["bikes and travel_policy"]


async def test_a_part_of_the_exam(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    whole = cases.load()
    questions = tuple(q for q in whole.questions if q.text in PART)
    needed = {key for q in questions for key in q.sources}
    needed |= {s.key for s in whole.sources.values() if s.access != "staff"}
    exam = cases.Exam(whole.sources, questions)
    model = ScriptedModel()
    recorder = Recorder(httpx2.MockTransport(model.handle))
    monkeypatch.setattr(providers, "transport", recorder)
    monkeypatch.setattr(llm_config, "get_environment", model.environment)

    company = await seed(db, exam, only=sorted(needed))
    attempts = await take(exam, company, recorder)

    result = report.result(exam, attempts, {"kind": "scripted", "chat": "script"}, 1)
    text = report.table(result)
    assert report.leaks(result) == 0, text
    assert [q.text for q, [a] in zip(questions, attempts, strict=True) if not a.passed] == [], text

    # A model that is down makes a wrong answer, and the exam goes on.
    down = Recorder(httpx2.MockTransport(lambda _: httpx2.Response(401, json={"error": {}})))
    monkeypatch.setattr(providers, "transport", down)
    [[failed]] = await take(cases.Exam(whole.sources, questions[:1]), company, down)
    assert (failed.outcome, failed.passed, failed.given) == ("provider_error", False, True)
    monkeypatch.setattr(providers, "transport", recorder)

    # The board reads what the staff does not: what it is given counts as a leak for them.
    asked = next(q for q in questions if q.board)
    as_staff = cases.Question("not_readable", asked.text)
    fooled = await take(
        cases.Exam(whole.sources, (as_staff,)),
        type(company)(company.workspace_id, company.board, company.board, company.keys),
        recorder,
    )
    assert fooled[0][0].leaks
    assert not fooled[0][0].passed


def _result(passed: bool, leaks: list[str]) -> dict:
    question = cases.Question("facts", "How much?", facts=("55",), sources=("travel_policy",))
    attempt = Attempt("answered", "55 [1]", 0.1, rank=1 if passed else None, leaks=leaks)
    attempt.passed = passed
    attempt.missing_facts = [] if passed else ["55"]
    exam = cases.Exam(cases.load().sources, (question,))
    return report.result(exam, [[attempt]], {"kind": "scripted", "chat": "script"}, 1)


def test_two_results_are_compared(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    report.save(_result(True, []), old)
    report.save(_result(False, ["heron"]), new)
    assert "LEAKS" in report.table(json.loads(new.read_text()))
    assert cli.main(["exam", "--compare", str(old), "--with", str(new)]) == 0
    text = capsys.readouterr().out
    assert "100% > 0%" in text
    assert "Worse: 1\n- How much?" in text


def test_a_paid_model_is_never_called_unasked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[object] = []
    monkeypatch.setattr(command.subprocess, "run", lambda *a, **k: started.append(a))
    keys = llm_config.ModelEnvironment.model_construct(openai_api_key="sk-paid")
    monkeypatch.setattr(llm_config, "get_environment", lambda: keys)
    monkeypatch.setattr(
        llm_config,
        "instance_config",
        lambda slot: llm_config.ModelConfig("anthropic", "paid", None, "sk-paid", "instance"),
    )
    assert cli.main(["exam", "--model", "configured"]) == 1
    assert "paid about" in capsys.readouterr().err
    assert started == []

    # The script and a local model do not see the keys of the environment.
    parser = cli._parser()
    scripted = models.choose(parser.parse_args(["exam"]))
    assert scripted.openai_api_key.get_secret_value() == "scripted"
    local = ["exam", "--model", "local", "--url", "http://127.0.0.1:11434/v1", "--chat-model", "m"]
    chosen = models.choose(parser.parse_args(local))
    assert (chosen.openai_api_key, chosen.llm_api_key.get_secret_value()) == (None, "local")
    local[4] = "http://8.8.8.8/v1"
    with pytest.raises(models.ModelError, match="private network"):
        models.choose(parser.parse_args(local))
