"""Which model takes the exam. A key found in the environment is used only when asked for."""

import argparse
import ipaddress
import socket
from typing import Any
from urllib.parse import urlsplit

import httpx2
from pydantic import SecretStr

from syna.exam import cases
from syna.exam.run import Recorder
from syna.exam.scripted import ScriptedModel
from syna.llm import config as llm_config
from syna.llm import providers
from syna.llm.config import ModelEnvironment


class ModelError(Exception):
    """The model asked for cannot take the exam, in words for the operator."""


def repeats(args: argparse.Namespace) -> int:
    return args.repeat or (1 if args.model == "scripted" else 3)


def choose(args: argparse.Namespace) -> ModelEnvironment:
    """The settings of the models of this run, and nothing else of the environment."""
    if args.model == "scripted":
        return ScriptedModel().environment()
    if args.model == "local":
        if not args.url or not args.chat_model:
            raise ModelError("A local model needs --url and --chat-model")
        if not _is_local(args.url):
            raise ModelError(f"{args.url} is not on this computer or on a private network")
        key = SecretStr("local")
        vectors = args.embedding_model is not None
        return ModelEnvironment.model_construct(
            llm_provider="openai_compatible",
            llm_base_url=args.url,
            llm_api_key=key,
            llm_chat_model=args.chat_model,
            llm_fast_model=args.chat_model,
            **(
                {
                    "embedding_base_url": args.url,
                    "embedding_api_key": key,
                    "embedding_model": args.embedding_model,
                }
                if vectors
                else {}
            ),
        )
    if llm_config.instance_config("chat") is None:
        raise ModelError("No chat model is configured in the environment of the server")
    return llm_config.get_environment()


def describe(args: argparse.Namespace) -> str:
    """What a run with the configured model does, before it is agreed to."""
    questions = cases.load().questions
    # A follow-up is a first question, its rewriting and the question itself.
    calls = (len(questions) + 2 * sum(q.before is not None for q in questions)) * repeats(args)
    chat = llm_config.instance_config("chat")
    assert chat is not None
    return (
        f"The exam calls the model {chat.model} about {calls} times, and the one that makes "
        "vectors if there is one. The provider bills them. Only the invented company is sent."
    )


def install(args: argparse.Namespace) -> tuple[Recorder, dict[str, Any]]:
    """Use the models of this run in this process, keeping what they are sent."""
    environment = choose(args)
    inner: httpx2.AsyncBaseTransport
    if args.model == "scripted":
        inner = httpx2.MockTransport(ScriptedModel().handle)
    else:
        inner = httpx2.AsyncHTTPTransport()
    recorder = Recorder(inner)
    providers.transport = recorder
    llm_config.get_environment = lambda: environment
    names = {
        slot: found.model if (found := llm_config.instance_config(slot)) else None
        for slot in ("chat", "fast", "embedding")
    }
    return recorder, {"kind": args.model, **names, "repeat": repeats(args)}


def _is_local(url: str) -> bool:
    host = urlsplit(url).hostname
    if not host:
        return False
    try:
        found = {ipaddress.ip_address(entry[4][0]) for entry in socket.getaddrinfo(host, None)}
    except OSError as error:
        raise ModelError(f"{host} cannot be found") from error
    return all(address.is_private or address.is_loopback for address in found)
