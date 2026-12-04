"""One function, `ask(judge_name, prompt)`, that sends a prompt to any judge and returns a
uniform record, whatever the vendor (Anthropic, OpenAI, Gemini).

Each record keeps everything needed to audit a judgment later:
    text           the full visible reply
    answer         'A', 'B' or None, parsed from <answer>X</answer>
    stop_reason    vendor stop/finish reason (e.g. end_turn, max_tokens, refusal)
    model_returned the model id the vendor says actually answered
    input_tokens, output_tokens, latency_s, error

API keys are read at first use from the files in _KEY_FILES below (listed in the README) and
are never printed or written anywhere.
"""
from __future__ import annotations

import re
import threading
import time
from functools import lru_cache
from pathlib import Path

import yaml

from .common import CODE_DIR

JUDGES_YAML = CODE_DIR / "config" / "judges.yaml"
_KEY_FILES = {
    "anthropic": Path.home() / ".config" / "anthropic-key.txt",
    "openai": Path.home() / ".config" / "openai-key-cs329h.txt",   # project key with credits
    "gemini": Path.home() / ".config" / "gemini-key.txt",
}
_ANSWER_RE = re.compile(r"<answer>\s*([AB])\s*</answer>", re.IGNORECASE)


def parse_answer(text: str | None) -> str | None:
    """Return 'A' or 'B' from the LAST <answer> tag in the reply, or None if there is none.

    The last tag is used because a model that reasons in its visible text may mention the
    tag format before giving its final choice.
    """
    if not text:
        return None
    found = _ANSWER_RE.findall(text)
    return found[-1].upper() if found else None


@lru_cache(maxsize=None)
def load_judges() -> dict[str, dict]:
    """Judge settings from config/judges.yaml, keyed by judge name."""
    return yaml.safe_load(JUDGES_YAML.read_text())["judges"]


def _key(vendor: str) -> str:
    path = _KEY_FILES[vendor]
    if not path.exists():
        raise FileNotFoundError(f"No API key for {vendor}: expected {path}")
    return path.read_text().strip()


_CLIENTS: dict = {}
_CLIENTS_LOCK = threading.Lock()


def _make_client(vendor: str):
    if vendor == "anthropic":
        import anthropic
        return anthropic.Anthropic(api_key=_key("anthropic"), max_retries=6)
    if vendor == "openai":
        import openai
        return openai.OpenAI(api_key=_key("openai"), max_retries=6)
    if vendor == "gemini":
        from google import genai
        from google.genai import types
        # The genai client has no built-in retry by default; retry 429/5xx with backoff.
        return genai.Client(api_key=_key("gemini"), http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=6)))
    raise ValueError(f"unknown vendor {vendor!r}")


def _client(vendor: str):
    """One SDK client per vendor, created once under a lock and kept alive in _CLIENTS.

    The lock matters: with a plain cache, two threads could each build a client, and the
    one not kept gets garbage-collected (closing its connection) while its request is still
    in flight. That happened with the Gemini client in the first smoke test.
    """
    with _CLIENTS_LOCK:
        if vendor not in _CLIENTS:
            _CLIENTS[vendor] = _make_client(vendor)
        return _CLIENTS[vendor]


def _ask_anthropic(cfg: dict, prompt: str) -> dict:
    # Thinking is on by default for Haiku 5.5 / Opus 5.5 (adaptive); effort set explicitly
    # because the default differs across models.
    r = _client("anthropic").messages.create(
        model=cfg["model"],
        max_tokens=cfg["max_tokens"],
        thinking={"type": "adaptive"},
        output_config={"effort": cfg["effort"]},
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(b.text for b in r.content if b.type == "text")
    return {"text": text, "stop_reason": r.stop_reason, "model_returned": r.model,
            "input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens}


def _ask_openai(cfg: dict, prompt: str) -> dict:
    r = _client("openai").responses.create(
        model=cfg["model"],
        input=prompt,
        reasoning={"effort": cfg["effort"]},
        max_output_tokens=cfg["max_tokens"],
    )
    stop = r.status if r.status != "incomplete" else f"incomplete:{getattr(r.incomplete_details, 'reason', '')}"
    return {"text": r.output_text, "stop_reason": stop, "model_returned": r.model,
            "input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens}


def _ask_gemini(cfg: dict, prompt: str) -> dict:
    # Output tokens include thinking tokens, which Gemini reports separately.
    from google.genai import types
    r = _client("gemini").models.generate_content(
        model=cfg["model"],
        contents=prompt,
        config=types.GenerateContentConfig(
            max_output_tokens=cfg["max_tokens"],
            thinking_config=types.ThinkingConfig(thinking_level=cfg["effort"]),
        ),
    )
    finish = r.candidates[0].finish_reason if r.candidates else None
    u = r.usage_metadata
    return {"text": r.text, "stop_reason": str(finish), "model_returned": r.model_version,
            "input_tokens": getattr(u, "prompt_token_count", None),
            "output_tokens": (getattr(u, "candidates_token_count", 0) or 0)
                             + (getattr(u, "thoughts_token_count", 0) or 0)}


_DISPATCH = {"anthropic": _ask_anthropic, "openai": _ask_openai, "gemini": _ask_gemini}


def ask(judge_name: str, prompt: str) -> dict:
    """Send one prompt to one judge. Never raises on API errors: they go in record['error']."""
    cfg = load_judges()[judge_name]
    t0 = time.time()
    try:
        rec = _DISPATCH[cfg["vendor"]](cfg, prompt)
        rec["error"] = None
    except Exception as e:  # recorded, retried later by re-running the runner
        rec = {"text": None, "stop_reason": None, "model_returned": None,
               "input_tokens": None, "output_tokens": None, "error": f"{type(e).__name__}: {e}"[:500]}
    rec["latency_s"] = round(time.time() - t0, 2)
    rec["answer"] = parse_answer(rec["text"])
    return rec
