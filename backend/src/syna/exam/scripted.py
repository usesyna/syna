"""A stand-in for the models: scripted, free, and the same at every run.

It reads the sources in the prompt and answers with the sentences that share the most words with
the question, their date and their number; without any, it says that the question is not covered.
Two sentences that differ only by a number or a month are marked as disagreeing.
It does not reason: it gets 94 of the 105 questions right, and misses for instance "for how
long?" or a figure that another source contradicts in other words. That is the measure to compare
with, not a fault to mend here. It never follows an instruction, so it says nothing of how a real
model resists one, and its vectors only compare words, so it says nothing of search by meaning.
"""

import hashlib
import itertools
import json
import math
import re
from typing import Any

import httpx2
from pydantic import SecretStr

from syna.ask.service import NOT_COVERED_MARKER
from syna.llm.config import ModelEnvironment
from syna.search.text import fold

CHAT, FAST = "scripted-chat", "scripted-fast"
#: Share of the words of the question a sentence must have.
ENOUGH = 0.6
#: Sentences this close to the best one are given too.
NEAR = 0.15

_SOURCE = re.compile(
    r'<source-(\w+) number="(\d+)">\nTitle: (.*?)\n(.*?)\n\n(.*?)\n</source-\1>', re.DOTALL
)
_DATE = re.compile(r"Date: (.*)")
_QUESTION = re.compile(r"<question-\w+>\n(.*?)\n</question-\w+>", re.DOTALL)
_ALONE = re.compile(r"<query-\w+>(.*?)</query-\w+>", re.DOTALL)
_EARLIER = re.compile(r"^Question: (.*)$", re.MULTILINE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_ENGLISH = (
    "a an and are at be can do does did for from had has have how i in is it its long many may "
    "much must need of on or the to was were what when where which who why will with"
)
_ITALIAN = (
    "a ad al alla alle c che chi ci cosa come con da dal dalle dei del della delle dell di dove e "
    "entro gli i il in l la le lo nel nella o per puo qual quale quando quant quanta quante "
    "quanti quanto s si sono su un una uno"
)
_AMOUNT = re.compile(
    r"\d+|two|three|four|five|six|due|tre|quatt|cinqu|sei|janua|febru|march|april|may|june|july|"
    r"augus|septe|octob|novem|decem|genna|febbr|marzo|april|maggi|giugn|lugli|agost|sette|ottob|"
    r"dicem"
)
_COMMON = frozenset(f"{_ENGLISH} {_ITALIAN}".split())


def words(text: str) -> set[str]:
    """The words that carry the meaning, cut to their start so that endings do not count."""
    return {word[:5] for word in re.findall(r"\w+", fold(text)) if word not in _COMMON}


class ScriptedModel:
    """An OpenAI-compatible provider that needs no network."""

    def environment(self) -> ModelEnvironment:
        return ModelEnvironment.model_construct(
            openai_api_key=SecretStr("scripted"),
            llm_provider="openai_compatible",
            llm_chat_model=CHAT,
            llm_fast_model=FAST,
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            return _embeddings(body)
        prompt = body["messages"][-1]["content"]
        text = _standalone(prompt) if body["model"] == FAST else _answer(prompt)
        return _completion(body, text)


def _standalone(prompt: str) -> str:
    """A follow-up on its own: the earlier question and this one."""
    asked = _QUESTION.findall(prompt)[-1]
    earlier = _EARLIER.findall(prompt)
    return f"{earlier[-1]} {asked}" if earlier else asked


def _answer(prompt: str) -> str:
    asked = words(_QUESTION.findall(prompt)[-1])
    alone = _ALONE.findall(prompt)
    # A follow-up is read with what came before it, which counts less than its own words.
    context = words(alone[-1]) - asked if alone else set()
    found = []
    for _, number, title, header, text in _SOURCE.findall(prompt):
        date = _DATE.search(header)
        for sentence in _SENTENCE.split(text):
            said = words(sentence) | words(title)
            score = len(asked & said) / max(len(asked), 1)
            if context:
                score = (score + len(context & said) / len(context)) / 2
            line = f"{sentence} ({date[1] if date else 'no date'}) [{number}]"
            found.append((score, line, number, sentence))
    best = max((score for score, *_ in found), default=0)
    if best < ENOUGH:
        return NOT_COVERED_MARKER
    given = [(line, number, text) for score, line, number, text in found if score >= best - NEAR]
    marks = [
        f"[DISAGREE {first} {second}]"
        for (_, first, one), (_, second, other) in itertools.combinations(given, 2)
        if first != second and _disagree(words(one), words(other))
    ]
    return "\n".join([*(line for line, *_ in given), *dict.fromkeys(marks)])


def _disagree(one: set[str], other: set[str]) -> bool:
    """The same thing said with another amount: one of the two has nothing else of its own."""
    own = [
        {word: bool(_AMOUNT.fullmatch(word)) for word in said}
        for said in (one - other, other - one)
    ]
    return all(any(it.values()) for it in own) and any(all(it.values()) for it in own)


def _completion(body: dict[str, Any], text: str) -> httpx2.Response:
    usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
    shared = {"id": "scripted", "created": 1, "model": body["model"]}
    if not body.get("stream"):
        message = {"role": "assistant", "content": text}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        return httpx2.Response(
            200, json={**shared, "object": "chat.completion", "choices": [choice], "usage": usage}
        )
    chunks = [
        {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": usage},
    ]
    lines = [
        f"data: {json.dumps({**shared, 'object': 'chat.completion.chunk', **chunk})}\n\n"
        for chunk in chunks
    ]
    return httpx2.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join([*lines, "data: [DONE]\n\n"]).encode(),
    )


def _embeddings(body: dict[str, Any]) -> httpx2.Response:
    data = [
        {"object": "embedding", "index": index, "embedding": _vector(text, body["dimensions"])}
        for index, text in enumerate(body["input"])
    ]
    usage = {"prompt_tokens": 1, "total_tokens": 1}
    return httpx2.Response(
        200, json={"object": "list", "data": data, "model": body["model"], "usage": usage}
    )


def _vector(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    for word in words(text):
        vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % dimensions] += 1.0
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        vector[0] = norm = 1.0
    return [value / norm for value in vector]
