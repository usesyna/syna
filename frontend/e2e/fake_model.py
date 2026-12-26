"""A deterministic OpenAI-compatible chat model for the end-to-end suite.

Automations ask the ``fast`` model for JSON of a given shape; this answers each
shape from the sources it was given, so that tests can predict what a rule
writes without calling a real provider:

* a summary: the first sentence of the first source;
* facts: the first sentence of each source, with that source as evidence;
* labels: the first allowed label named in the sources, else the first one;
* a property of a row: the option its text names, or its first sentence;
* what someone missed: the last three messages, each citing itself, questions for the reader;
* a text to change (no shape asked): the same text after "Changed:";
* statements (living blocks, digests): one per source, its title, citing it.

    python fake_model.py <port>

Serves ``POST /v1/chat/completions`` and ``GET /v1/models`` on 127.0.0.1.
"""

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SOURCE = re.compile(r'<source id="([^"]+)">\s*<title>(.*?)</title>\s*(.*?)</source>', re.DOTALL)


def _first_sentence(text: str) -> str:
    plain = " ".join(re.sub(r"[#*_`>\[\]()-]", " ", text).split())
    match = re.match(r"(.{3,200}?[.!?])(\s|$)", plain)
    return (match.group(1) if match else plain[:200]) or "Nothing to say."


def answer(body: dict) -> dict:
    prompt = body["messages"][-1]["content"]
    sources = SOURCE.findall(prompt)
    properties = body["response_format"]["json_schema"]["schema"]["properties"]
    if "sentences" in properties and '"messages"' in prompt[:20]:
        lines = json.loads(prompt)["messages"]
        return {
            "sentences": [
                {
                    "text": f"{line['from']}: {_first_sentence(line['text'])}",
                    "cites": [line["number"]],
                    "for_you": line["text"].rstrip().endswith("?"),
                }
                for line in lines[-3:]
            ]
        }
    if "summary" in properties:
        return {"summary": _first_sentence(sources[0][2] if sources else prompt)}
    if "facts" in properties:
        return {
            "facts": [
                {"statement": _first_sentence(text), "evidence_ids": [source_id]}
                for source_id, _, text in sources[:3]
            ]
        }
    if "labels" in properties:
        allowed = [label for label in properties["labels"]["items"]["enum"] if label != "none"]
        text = " ".join(f"{title} {body_text}" for _, title, body_text in sources).casefold()
        named = [label for label in allowed if label.casefold() in text]
        return {"labels": (named or allowed)[:1]}
    if "value" in properties and prompt.startswith("{"):
        record = json.loads(prompt)
        written = " ".join([*record["row"]["values"].values(), record["row"]["body"]]).strip()
        folded = written.casefold()
        named = [name for name in record.get("options", ()) if name.casefold() in folded]
        if "options" in record:
            return {"value": named[0] if named else None}
        return {"value": _first_sentence(written) if written else None}
    return {
        "statements": [
            {"text": (title or _first_sentence(text)).strip(), "source_ids": [source_id]}
            for source_id, title, text in sources[:6]
        ]
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/").endswith("/models"):
            self._send(200, {"object": "list", "data": [{"id": "fake-fast", "object": "model"}]})
        else:
            self._send(404, {"error": {"message": "unknown"}})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if not self.path.endswith("/chat/completions"):
            self._send(404, {"error": {"message": "unknown"}})
            return
        if "response_format" in body:
            content = json.dumps(answer(body))
        else:
            record = json.loads(body["messages"][-1]["content"])
            content = f"Changed: {record.get('text') or record.get('passage')}"
        self._send(
            200,
            {
                "id": "fake",
                "object": "chat.completion",
                "created": 1,
                "model": body.get("model", "fake-fast"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 800, "completion_tokens": 60, "total_tokens": 860},
            },
        )

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
