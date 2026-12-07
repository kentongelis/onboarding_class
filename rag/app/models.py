"""Every call to a paid model goes through one of two small interfaces: Embedder and LLM.

Each has a real version (OpenAI / Anthropic) and a fake version (offline, free, deterministic).
Tests and fake-mode evals use the fakes, so they make no network calls.
"""
import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app import config

# ---------------------------------------------------------------- interfaces


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one 1536-number vector per text, in the same order."""
        ...


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int


class LLM(Protocol):
    def complete(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        """Send one prompt. If json_schema is given, the reply text is JSON matching it."""
        ...


# ---------------------------------------------------------------- fakes


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class FakeEmbedder:
    """Bag-of-words vector: each word is hashed into one of 1536 slots, then the vector is normalised.

    Texts sharing words get similar vectors, so similarity search behaves sensibly in tests.
    """

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * config.EMBEDDING_DIMS
        for w in words(text):
            vec[int(hashlib.md5(w.encode()).hexdigest(), 16) % config.EMBEDDING_DIMS] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


STOPWORDS = set("""a an and are as at be by can do does for from get got have how i if in is it its many may me
much my of on or our should the their there this to was we what when where which who whom why will with you your""".split())
_PASSAGE = re.compile(r'<passage id="(\d+)"[^>]*>\n(.*?)\n</passage>', re.S)
_QUESTION = re.compile(r"<question>\n(.*?)\n</question>", re.S)
# Mirrors the system prompt rule: questions about the asker's own data can't be answered from policies.
_PERSONAL = re.compile(r"\b(do i have|have i|i have left|my (balance|salary|pay|review|remaining))\b", re.I)


def _stem(word: str) -> str:
    """Very rough stemming so 'reported'/'report' and 'days'/'day' match."""
    for suffix in ("ing", "ed", "ly", "es", "s"):
        if word.endswith(suffix) and len(word) > len(suffix) + 2:
            return word[: -len(suffix)]
    return word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in words(text) if w not in STOPWORDS}


def _candidates(body: str) -> list[str]:
    """Sentences and lines of a passage. A table row is read together with its header row."""
    out, header = [], None
    for line in body.split("\n"):
        if line.lstrip().startswith("|"):
            if set(line) <= set("|-: "):
                continue  # the |---|---| separator row
            if header is None:
                header = line
            else:
                out.append(f"{header}\n{line}")
            continue
        header = None
        out += [s for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
    return out


def extractive_answer(system: str, user: str) -> str:
    """A tiny stand-in for the real model, used in fake mode.

    Picks the sentence (or table row) whose words, together with its section heading, cover the most
    of the question's meaningful words. It answers with that sentence and cites its passage only if it
    covers more than half of them (and at least 2); otherwise it says the passages don't answer it.
    """
    not_answerable = json.dumps({"answerable": False, "answer": "", "cited_chunk_ids": []})
    question = _QUESTION.search(user)
    question_text = question.group(1) if question else ""
    if _PERSONAL.search(question_text):
        return not_answerable
    q = _stems(question_text)
    best = (0, "", 0)  # (overlap, sentence, chunk id)
    for chunk_id, body in _PASSAGE.findall(user):
        heading, _, body = body.partition("\n\n")  # "Title > Section" prefix line, then the text
        for sentence in _candidates(body):
            overlap = len(q & (_stems(sentence) | _stems(heading)))
            if overlap > best[0]:
                best = (overlap, sentence.strip(), int(chunk_id))
    overlap, sentence, chunk_id = best
    if overlap >= 2 and overlap > len(q) / 2:
        return json.dumps({"answerable": True, "answer": sentence, "cited_chunk_ids": [chunk_id]})
    return not_answerable


class FakeLLM:
    """Returns whatever `respond(system, user)` returns. Tests pass their own `respond` to script answers;
    by default it uses `extractive_answer` above."""

    def __init__(self, respond: Callable[[str, str], str] | None = None):
        self.respond = respond or extractive_answer
        self.calls = 0
        self.prompts: list[str] = []  # lets tests check exactly what was sent to the "model"

    def complete(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        self.calls += 1
        self.prompts.append(user)
        text = self.respond(system, user)
        return LLMResult(text, input_tokens=len(words(system + " " + user)), output_tokens=len(words(text)))


# ---------------------------------------------------------------- real models


class OpenAIEmbedder:
    def __init__(self):
        from openai import OpenAI

        self.client = OpenAI(api_key=config.OPENAI_API_KEY)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for i in range(0, len(texts), 100):  # the API takes batches of inputs
            resp = self.client.embeddings.create(model=config.EMBEDDING_MODEL, input=texts[i:i + 100])
            vectors += [d.embedding for d in resp.data]
        return vectors


class AnthropicLLM:
    def __init__(self):
        import anthropic

        self.client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY or None)

    def complete(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        output_config: dict = {"effort": "low"}  # a simple task: keep cost and latency low
        if json_schema:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        resp = self.client.messages.create(
            model=config.LLM_MODEL,
            max_tokens=4096,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config=output_config,
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        return LLMResult(text, resp.usage.input_tokens, resp.usage.output_tokens)


# ---------------------------------------------------------------- choose real or fake


def get_embedder() -> Embedder:
    return OpenAIEmbedder() if config.MODEL_MODE == "real" else FakeEmbedder()


def get_llm() -> LLM:
    return AnthropicLLM() if config.MODEL_MODE == "real" else FakeLLM()
