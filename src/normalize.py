"""Text normalization: comment stripping, code length, and a key for finding duplicate designs.

Two samples count as duplicates when their code is identical after removing comments and
all whitespace, so formatting-only differences don't create fake "different" designs.

Length (the l in Eq. 1) is measured in characters AFTER removing comments, with trailing
whitespace and blank lines dropped, so a judge's length preference is not confounded with
how many comments a model happens to write (comment rates range from 0.6% to 55% by model).
"""
from __future__ import annotations

import hashlib
import re

# One pass over the text that matches, in order: a string literal, a // comment, a /* */
# comment. Strings are matched first so a "//" inside a $display string is not treated as
# a comment; they are put back unchanged.
_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)


def strip_comments(code: str) -> str:
    """Remove // and /* */ comments (but not comment-like text inside string literals).

    Blank lines left behind and trailing whitespace are removed too.
    """
    def repl(m: re.Match) -> str:
        tok = m.group(0)
        if tok.startswith('"'):
            return tok
        # Keep newlines for block comments so the tokens on either side are not glued together.
        return "\n" * tok.count("\n") if tok.startswith("/*") else ""

    no_comments = _TOKEN_RE.sub(repl, code)
    lines = [ln.rstrip() for ln in no_comments.splitlines()]
    return "\n".join(ln for ln in lines if ln.strip()) + "\n"


def has_comments(code: str) -> bool:
    """True if the code contains at least one // or /* */ comment."""
    return any(not m.group(0).startswith('"') for m in _TOKEN_RE.finditer(code))


def code_length(code: str) -> int:
    """Characters of code after comment stripping (the length used in Eq. 1)."""
    return len(strip_comments(code))


def dedupe_key(code: str) -> str:
    """Hash of the comment-free code with all whitespace removed."""
    compact = re.sub(r"\s+", "", strip_comments(code))
    return hashlib.sha1(compact.encode()).hexdigest()[:16]


if __name__ == "__main__":
    # Tiny self-check, run with: python -m src.normalize
    src = 'module m; // c1\n  /* block\n comment */ initial $display("a // b");\nendmodule\n'
    out = strip_comments(src)
    assert "c1" not in out and "block" not in out and '"a // b"' in out, out
    assert has_comments(src) and not has_comments(out)
    assert dedupe_key(src) == dedupe_key(out.replace("  ", "    "))
    print("normalize self-check ok")
