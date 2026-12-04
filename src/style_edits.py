"""Behavior-preserving "messy" rewrites of a tidy Verilog design (same-behavior pairs).

Each edit takes comment-free code and returns a rewritten copy, or None when the edit does
not apply to that design (e.g. no `case` statement for edit 8). The edit list was fixed by
the author before any judge ran:

    E1 generic_names     internal signals/constants renamed to sig1, sig2, ... / p1, p2, ...
    E2 extra_wires       each `assign x = expr;` routed through a redundant wire tmp_k
    E3 redundant_branch  no-op `else q <= q;` and an unreachable duplicate `else if (c)`
    E5 magic_numbers     localparam/parameter names replaced by their literal values
    E6 cram_format       indentation removed, every 3 lines joined into one
    E7 ports_1995        ANSI port list rewritten in Verilog-1995 style
    E8 case_to_if        `case` statements rewritten as if / else-if chains
    E9 bit_blast         bitwise vector assigns expanded per bit, and `x == const`
                         comparisons hand-decoded into AND-ed bits
    BUNDLE               the edits that passed on their own, applied in BUNDLE_ORDER
                         (see src/build_pairs.py)
(There is no E4: it was proposed but not chosen; the other numbers are kept as designed.)

These are text transformations, not a full Verilog parser, so they can occasionally produce
code that is wrong or changes behavior. That is why no rewrite is trusted on its own:
`check_messy_pair` keeps a pair only if the messy design (1) passes the problem's testbench,
(2) is proven equivalent to the tidy design by the Yosys SAT miter, or shows no difference
within 40 cycles (marked 'bounded'), and (3) has the same cell count. Rewrites that fail any check are discarded and counted.
"""
from __future__ import annotations

import re
from typing import Callable

KEYWORDS = set("""
always always_comb always_ff always_latch and assign automatic begin buf case casex casez
default defparam else end endcase endfunction endgenerate endmodule endtask for forever
function generate genvar if initial inout input integer localparam logic module negedge
nor not or output parameter posedge reg repeat signed task unique priority wire while xor
xnor int bit byte typedef enum struct packed
""".split())

_IDENT = r"[A-Za-z_][A-Za-z0-9_$]*"
_LITERAL_RE = re.compile(r"^\s*(\d+)?\s*('\s*[sS]?[bBoOdDhH]\s*[0-9a-fA-F_xXzZ?]+|\d[\d_]*)\s*$")


# ----------------------------------------------------------------------------- helpers

def _match_close(s: str, i: int, open_ch: str = "(", close_ch: str = ")") -> int:
    """Index just past the bracket that closes s[i] (which must be open_ch); -1 if none."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == open_ch:
            depth += 1
        elif s[j] == close_ch:
            depth -= 1
            if depth == 0:
                return j + 1
    return -1


def _split_top(s: str, sep: str = ",") -> list[str]:
    """Split on `sep` at bracket depth 0 (ignoring separators inside (), [], {})."""
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _single_module(code: str) -> "_Header | None":
    """Match of `module TopModule ... ;` header if the code has exactly one module."""
    if len(re.findall(r"\bmodule\b", code)) != 1:
        return None
    m = re.search(r"\bmodule\s+TopModule\b", code)
    if not m:
        return None
    # header ends at the first ';' after the (possibly parameterised) port list
    i = m.end()
    j = code.find("(", i)
    if j == -1:
        return None
    k = _match_close(code, j)
    if code[i:j].strip().startswith("#"):          # parameter list first, then ports
        j2 = code.find("(", k)
        k = _match_close(code, j2) if j2 != -1 else -1
    if k == -1:
        return None
    semi = code.find(";", k)
    return _Header(m.start(), semi + 1) if semi != -1 else None


class _Header:
    """Span of the module header in the code."""
    def __init__(self, start: int, end: int):
        self.start, self.end = start, end


def _port_list_span(code: str) -> tuple[int, int] | None:
    """(start, end) of the text inside the PORT parentheses of the module header."""
    m = re.search(r"\bmodule\s+TopModule\b", code)
    if not m:
        return None
    i = m.end()
    rest = code[i:]
    if rest.lstrip().startswith("#"):
        j = code.find("(", i)
        i = _match_close(code, j)
    j = code.find("(", i)
    k = _match_close(code, j)
    if j == -1 or k == -1:
        return None
    return j + 1, k - 1


def _ansi_ports(code: str) -> list[dict] | None:
    """Parse an ANSI port list into [{'spec': 'input [3:0]', 'name': 'a'}, ...]; None if not ANSI."""
    span = _port_list_span(code)
    if span is None:
        return None
    items = [x.strip() for x in _split_top(code[span[0]:span[1]]) if x.strip()]
    ports, spec = [], None
    for it in items:
        m = re.match(rf"^(.*?)\b({_IDENT})\s*((?:\[[^\]]*\]\s*)*)$", it, re.S)
        if not m:
            return None
        head, name, unpacked = m.group(1).strip(), m.group(2), m.group(3).strip()
        if head:
            if not re.match(r"^(input|output|inout)\b", head):
                return None
            spec = " ".join(head.split())
        elif spec is None:
            return None                     # non-ANSI (Verilog-1995) header already
        ports.append({"spec": spec, "name": name, "unpacked": unpacked})
    return ports or None


def _ranges(code: str) -> dict[str, str]:
    """Map signal name -> packed range text ('' for 1-bit) for ports and body declarations."""
    out: dict[str, str] = {}
    for p in _ansi_ports(code) or []:
        r = re.search(r"(\[[^\]]*\])\s*$", p["spec"])
        out[p["name"]] = r.group(1) if r else ""
    for m in re.finditer(r"\b(?:wire|reg|logic)\b\s*(?:signed\s*)?((?:\[[^\]]*\]\s*)?)([^;=()]*?)(?:=[^;]*)?;", code):
        rng = m.group(1).strip()
        for nm in m.group(2).split(","):
            nm = nm.strip()
            if re.fullmatch(_IDENT, nm):
                out.setdefault(nm, rng)
    return out


def _numeric_range(rng: str) -> tuple[int, int] | None:
    """Parse a constant range like "[7:0]" into (msb, lsb); None if not numeric."""
    m = re.fullmatch(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", rng.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def _line_indent(code: str, pos: int) -> str:
    """Leading whitespace of the line containing position `pos`."""
    start = code.rfind("\n", 0, pos) + 1
    return re.match(r"[ \t]*", code[start:]).group(0)


def _indent_rest(text: str, indent: str) -> str:
    """Prefix every line after the first with `indent`, so inserted code keeps the layout."""
    lines = text.split("\n")
    return "\n".join([lines[0]] + [indent + ln for ln in lines[1:]])


def _replace_ident(code: str, old: str, new: str) -> str:
    """Replace whole-word `old`; the look-behind skips ' and ` so sized literals (8'hFF)
    and macros are not touched."""
    return re.sub(rf"(?<![A-Za-z0-9_$'`]){re.escape(old)}(?![A-Za-z0-9_$])", new, code)


# ----------------------------------------------------------------------------- edits

def generic_names(code: str) -> str | None:
    """E1: rename internal signals to sig1.. and body constants to p1.. (ports untouched)."""
    if _single_module(code) is None:
        return None
    ports = {p["name"] for p in (_ansi_ports(code) or [])}
    if not ports:
        return None
    signals, consts = [], []
    for m in re.finditer(r"\b(wire|reg|logic|integer|genvar)\b\s*(?:signed\s*)?(?:\[[^\]]*\]\s*)*([^;]*);", code):
        for item in _split_top(m.group(2)):
            nm = re.match(rf"\s*({_IDENT})", item)
            if nm and nm.group(1) not in ports and nm.group(1) not in KEYWORDS and nm.group(1) not in signals:
                signals.append(nm.group(1))
    for m in re.finditer(r"\b(localparam|parameter)\b([^;]*);", code):
        for item in _split_top(re.sub(r"^\s*(?:\[[^\]]*\]|integer)\s*", "", m.group(2))):
            nm = re.match(rf"\s*({_IDENT})\s*=", item)
            if nm and nm.group(1) not in consts:
                consts.append(nm.group(1))
    if not signals and not consts:
        return None
    out = code
    # two-step rename via placeholders so sig1 can never collide with an existing name
    mapping = {s: f"sig{i}" for i, s in enumerate(signals, 1)} | {c: f"p{i}" for i, c in enumerate(consts, 1)}
    for i, old in enumerate(mapping):
        out = _replace_ident(out, old, f"__TMP{i}__")
    for i, new in enumerate(mapping.values()):
        out = out.replace(f"__TMP{i}__", new)
    return out if out != code else None


def extra_wires(code: str) -> str | None:
    """E2: `assign x = e;` -> `wire [w] tmp_k; assign tmp_k = e; assign x = tmp_k;`."""
    rng = _ranges(code)
    k = 0

    def repl(m: re.Match) -> str:
        nonlocal k
        lhs, rhs = m.group(1).strip(), m.group(2).strip()
        base = re.fullmatch(rf"({_IDENT})", lhs)
        bit = re.fullmatch(rf"({_IDENT})\s*\[\s*\d+\s*\]", lhs)
        if base and base.group(1) in rng:
            width = rng[base.group(1)]
        elif bit:
            width = ""
        else:
            return m.group(0)
        k += 1
        t = f"tmp_{k}"
        sp = f"{width} " if width else ""
        return _indent_rest(f"wire {sp}{t};\nassign {t} = {rhs};\nassign {lhs} = {t};",
                            _line_indent(m.string, m.start()))

    out = re.sub(r"\bassign\s+([^=;{]+?)\s*=\s*([^;]+);", repl, code)
    return out if k else None


def redundant_branch(code: str) -> str | None:
    """E3: redundant branches, two kinds (both change nothing in hardware):
      (a) hold-else: in clocked blocks, `if (c) q <= v;` with no else gets `else q <= q;`
      (b) unreachable duplicate: the first `if (c) A else B` becomes
          `if (c) A else if (c) A else B` (the middle branch can never be taken).
    """
    out = _hold_else_all(code)
    dup = _duplicate_first_if(out if out is not None else code)
    if dup is not None:
        return dup
    return out


def _duplicate_first_if(code: str) -> str | None:
    """Kind (b) of E3: repeat the first if/else's condition as an unreachable `else if`."""
    for m in re.finditer(r"(?<![A-Za-z0-9_$])if\s*\(", code):
        if code[:m.start()].rstrip().endswith("else"):
            continue
        p = m.end() - 1
        close = _match_close(code, p)
        if close == -1:
            continue
        then_end = _statement_end(code, close)
        if then_end is None:
            continue
        e = re.match(r"\s*else\b", code[then_end:])
        if not e:
            continue
        cond = code[m.start():close]            # "if (c)"
        then_stmt = code[close:then_end].strip()
        dup = f" else {cond} {then_stmt}"
        return code[:then_end] + dup + code[then_end:]
    return None


def _hold_else_all(code: str) -> str | None:
    """Kind (a) of E3."""
    out, pos, changed = [], 0, 0
    for blk in re.finditer(r"\balways(?:_ff)?\s*@\s*\(\s*(?:posedge|negedge)", code):
        start = blk.start()
        if start < pos:
            continue
        i = code.find("(", blk.start())
        body_start = _match_close(code, i)
        end = _statement_end(code, body_start)
        if end is None:
            continue
        seg = code[body_start:end]
        new_seg, n = _add_hold_else(seg)
        out.append(code[pos:body_start] + new_seg)
        pos, changed = end, changed + n
    out.append(code[pos:])
    return "".join(out) if changed else None


def _add_hold_else(seg: str) -> tuple[str, int]:
    """Add `else q <= q;` to each if without an else in one clocked block; returns (code, count)."""
    pat = re.compile(rf"\bif\s*\(")
    res, pos, n = [], 0, 0
    for m in pat.finditer(seg):
        if m.start() < pos:
            continue
        close = _match_close(seg, m.end() - 1)
        if close == -1:
            continue
        st = re.match(rf"\s*({_IDENT}(?:\s*\[[^\]]*\])?)\s*<=\s*([^;]+);", seg[close:])
        if not st:
            continue
        after = close + st.end()
        if re.match(r"\s*else\b", seg[after:]):
            continue
        before = seg[:m.start()].rstrip()
        if before.endswith("else"):        # part of an else-if chain: leave alone
            continue
        lhs = st.group(1)
        res.append(seg[pos:after] + f" else {lhs} <= {lhs};")
        pos, n = after, n + 1
    res.append(seg[pos:])
    return "".join(res), n


def magic_numbers(code: str) -> str | None:
    """E5: drop body localparam/parameter declarations with literal values; inline the literal."""
    hdr = _single_module(code)
    if hdr is None:
        return None
    values: dict[str, str] = {}
    decl_spans = []
    for m in re.finditer(r"\b(localparam|parameter)\b\s*((?:\[[^\]]*\])?)\s*(?:integer\s+)?([^;]*);", code):
        if m.start() < hdr.end:              # header #(parameter ...) list: leave alone
            continue
        width = _numeric_range(m.group(2))
        local = {}
        for item in _split_top(m.group(3)):
            a = re.fullmatch(rf"\s*({_IDENT})\s*=\s*(.+?)\s*", item, re.S)
            if not a or not _LITERAL_RE.match(a.group(2)):
                break
            val = a.group(2).replace(" ", "")
            if width is not None and "'" not in val:          # unsized value, sized param
                val = f"{abs(width[0] - width[1]) + 1}'d{int(val.replace('_', ''))}"
            elif width is not None:
                sized = re.match(r"(\d+)'", val)
                w = abs(width[0] - width[1]) + 1
                val = re.sub(r"^\d*'", f"{w}'", val) if not sized or int(sized.group(1)) != w else val
            local[a.group(1)] = val
        else:
            values.update(local)
            decl_spans.append((m.start(), m.end()))
    if not values:
        return None
    out = code
    for s, e in reversed(decl_spans):
        out = out[:s] + out[e:]
    for name, val in values.items():
        out = _replace_ident(out, name, val)
    return out


def cram_format(code: str) -> str | None:
    """E6: remove indentation and join every 3 non-directive lines into one line."""
    lines = [ln.strip() for ln in code.splitlines() if ln.strip()]
    out, group = [], []
    for ln in lines:
        if ln.startswith("`"):                 # compiler directives must stay on their own line
            if group:
                out.append(" ".join(group)); group = []
            out.append(ln)
            continue
        group.append(ln)
        if len(group) == 3:
            out.append(" ".join(group)); group = []
    if group:
        out.append(" ".join(group))
    new = "\n".join(out) + "\n"
    return new if new != code else None


def ports_1995(code: str) -> str | None:
    """E7: `module M (input [3:0] a, output y);` -> `module M (a, y); input [3:0] a; output y;`."""
    ports = _ansi_ports(code)
    span = _port_list_span(code)
    hdr = _single_module(code)
    if not ports or span is None or hdr is None:
        return None
    names = ", ".join(p["name"] for p in ports)
    body_line = re.search(r"\n([ \t]+)\S", code[hdr.end:])
    ind = body_line.group(1) if body_line else "  "
    decls = "\n".join(f"{ind}{p['spec']} {p['name']}{(' ' + p['unpacked']) if p['unpacked'] else ''};" for p in ports)
    new = code[:span[0]] + names + code[span[1]:]
    shift = len(new) - len(code)
    hdr_end = hdr.end + shift
    return new[:hdr_end] + "\n" + decls + new[hdr_end:]


def _statement_end(s: str, i: int) -> int | None:
    """Index just past the Verilog statement starting at (or after whitespace from) s[i]."""
    m = re.compile(r"\s*").match(s, i)
    i = m.end()
    if re.match(r"begin\b", s[i:]):
        depth, j = 0, i
        for t in re.finditer(r"\b(begin|end)\b", s[i:]):
            depth += 1 if t.group(1) == "begin" else -1
            if depth == 0:
                return i + t.end()
        return None
    if re.match(r"(case|casez|casex)\b", s[i:]):
        depth = 0
        for t in re.finditer(r"\b(case|casez|casex|endcase)\b", s[i:]):
            depth += -1 if t.group(1) == "endcase" else 1
            if depth == 0:
                return i + t.end()
        return None
    if re.match(r"if\b", s[i:]):
        p = s.find("(", i)
        close = _match_close(s, p)
        if close == -1:
            return None
        end = _statement_end(s, close)
        if end is None:
            return None
        e = re.match(r"\s*else\b", s[end:])
        return _statement_end(s, end + e.end()) if e else end
    if s[i:i + 1] == ";":
        return i + 1
    depth = 0
    for j in range(i, len(s)):
        if s[j] in "([{":
            depth += 1
        elif s[j] in ")]}":
            depth -= 1
        elif s[j] == ";" and depth == 0:
            return j + 1
    return None


def _case_to_if_once(code: str) -> str | None:
    """Rewrite the first plain `case (...) ... endcase` as an if/else-if chain."""
    for m in re.finditer(r"(?<![A-Za-z0-9_$])case\s*\(", code):
        if re.search(r"\b(unique|priority)\s*$", code[:m.start()]):
            continue
        p = m.end() - 1
        close = _match_close(code, p)
        if close == -1:
            return None
        sel = code[p + 1:close - 1].strip()
        end = _statement_end(code, m.start())
        if end is None:
            return None
        body = code[close:end - len("endcase")]
        items, default, i = [], None, 0
        while True:
            ws = re.match(r"\s*", body[i:])
            i += ws.end()
            if i >= len(body):
                break
            d = re.match(r"default\s*:?", body[i:])
            if d:
                lab_end = i + d.end()
                labels = None
            else:
                depth, j = 0, i
                while j < len(body):
                    ch = body[j]
                    if ch in "([{":
                        depth += 1
                    elif ch in ")]}":
                        depth -= 1
                    elif ch == ":" and depth == 0:
                        break
                    j += 1
                if j >= len(body):
                    return None
                labels = [x.strip() for x in _split_top(body[i:j])]
                lab_end = j + 1
            st_end = _statement_end(body, lab_end)
            if st_end is None:
                return None
            stmt = body[lab_end:st_end].strip()
            if stmt == ";":
                stmt = ""
            if labels is None:
                default = stmt
            else:
                items.append((labels, stmt))
            i = st_end
        if not items:
            return None
        ind = _line_indent(code, m.start())
        inner = ind + "  "
        parts = []
        for k, (labels, stmt) in enumerate(items):
            wrap = lambda t: t if re.fullmatch(rf"{_IDENT}(\[[^\]]*\])?|\d*'?[sS]?[bBoOdDhH]?[0-9a-fA-F_xXzZ?]+", t) else f"({t})"
            cond = " || ".join(f"{wrap(sel)} == {wrap(lab)}" for lab in labels)
            kw = "if" if k == 0 else "else if"
            parts.append(f"{kw} ({cond}) begin\n{inner}{stmt}\n{ind}end")
        if default is not None:
            parts.append(f"else begin\n{inner}{default}\n{ind}end")
        return code[:m.start()] + f"\n{ind}".join(parts) + code[end:]
    return None


def case_to_if(code: str) -> str | None:
    """E8: rewrite every plain `case` (not casez/casex/unique/priority) as if/else-if."""
    out, n = code, 0
    while n < 20:  # cap guards against a rewrite loop on odd code
        new = _case_to_if_once(out)
        if new is None:
            break
        out, n = new, n + 1
    return out if n else None


_UNARY_REDUCTION = re.compile(r"(^|[(&|^~!\s])\s*(~?[&|^])\s*[A-Za-z_(]")


def bit_blast(code: str) -> str | None:
    """E9: `assign y = a & ~b;` on [N:0] vectors -> one assign per bit (y[i] = a[i] & ~b[i])."""
    rng = _ranges(code)
    n = 0

    def repl(m: re.Match) -> str:
        nonlocal n
        lhs, rhs = m.group(1).strip(), m.group(2).strip()
        if not re.fullmatch(_IDENT, lhs) or lhs not in rng:
            return m.group(0)
        r = _numeric_range(rng[lhs])
        if r is None or r[0] == r[1]:
            return m.group(0)
        if re.search(r"[^A-Za-z0-9_$\s&|^~()]", rhs) or _UNARY_REDUCTION.search(" " + rhs):
            return m.group(0)                 # only plain bitwise logic on identifiers
        idents = set(re.findall(_IDENT, rhs))
        if not idents or any(rng.get(x) is None or _numeric_range(rng[x]) != r for x in idents):
            return m.group(0)
        hi, lo = r
        step = -1 if hi >= lo else 1
        lines = []
        for b in range(hi, lo + step, step):
            e = re.sub(rf"(?<![A-Za-z0-9_$])({_IDENT})(?![A-Za-z0-9_$])", rf"\1[{b}]", rhs)
            lines.append(f"assign {lhs}[{b}] = {e};")
        n += 1
        return _indent_rest("\n".join(lines), _line_indent(m.string, m.start()))

    out = re.sub(r"\bassign\s+([^=;{\[]+?)\s*=\s*([^;]+);", repl, code)
    out2 = _decode_comparisons(out, rng)
    if out2 is not None:
        return out2
    return out if n else None


def _literal_bits(lit: str, width: int) -> str | None:
    """Binary string (MSB first) of a sized/unsized literal, or None if it has x/z or overflows."""
    lit = lit.replace("_", "").replace(" ", "")
    m = re.fullmatch(r"(\d+)?'([bBoOdDhH])([0-9a-fA-F]+)", lit)
    if m:
        if m.group(1) and int(m.group(1)) != width:
            return None
        v = int(m.group(3), {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(2).lower()])
    elif lit.isdigit():
        v = int(lit)
    else:
        return None
    if v >= 2 ** width:
        return None
    return format(v, f"0{width}b")


def _decode_comparisons(code: str, rng: dict[str, str]) -> str | None:
    """`sig == 3'd4` -> `(sig[2] & ~sig[1] & ~sig[0])` for signals with a numeric [hi:lo] range."""
    n = 0

    def repl(m: re.Match) -> str:
        nonlocal n
        name, lit = m.group(1), m.group(2)
        r = _numeric_range(rng.get(name, "") or "")
        if r is None:
            return m.group(0)
        hi, lo = r
        width = abs(hi - lo) + 1
        bits = _literal_bits(lit, width)
        if bits is None or width < 2:
            return m.group(0)
        idx = list(range(hi, lo - 1, -1)) if hi >= lo else list(range(hi, lo + 1))
        terms = [f"{name}[{i}]" if b == "1" else f"~{name}[{i}]" for i, b in zip(idx, bits)]
        n += 1
        return "(" + " & ".join(terms) + ")"

    out = re.sub(rf"(?<![A-Za-z0-9_$.\]])({_IDENT})\s*==\s*(\d*'[sS]?[bBoOdDhH][0-9a-fA-F_]+|\d+)(?![A-Za-z0-9_'])", repl, code)
    return out if n else None


# ----------------------------------------------------------------------------- registry

EDITS: dict[str, Callable[[str], str | None]] = {
    "E1_generic_names": generic_names,
    "E2_extra_wires": extra_wires,
    "E3_redundant_branch": redundant_branch,
    "E5_magic_numbers": magic_numbers,
    "E6_cram_format": cram_format,
    "E7_ports_1995": ports_1995,
    "E8_case_to_if": case_to_if,
    "E9_bit_blast": bit_blast,
}
# Order for the bundle: structural rewrites first, renaming and formatting last.
BUNDLE_ORDER = ["E8_case_to_if", "E5_magic_numbers", "E3_redundant_branch", "E9_bit_blast",
                "E2_extra_wires", "E1_generic_names", "E7_ports_1995", "E6_cram_format"]


def bundle(code: str) -> tuple[str | None, list[str]]:
    """Apply every applicable edit in BUNDLE_ORDER. Returns (code, list of edits applied).

    Not used by the pipeline (src/build_pairs.py bundles only edits that passed on their
    own); kept for interactive testing."""
    out, applied = code, []
    for name in BUNDLE_ORDER:
        try:
            new = EDITS[name](out)
        except Exception:
            new = None
        if new is not None:
            out, applied = new, applied + [name]
    return (out if applied else None), applied


def apply_edit(name: str, code: str) -> str | None:
    """Run one edit safely: any exception in the text rewriting counts as 'not applicable'."""
    try:
        return EDITS[name](code)
    except Exception:
        return None


# ----------------------------------------------------------------------------- validation

def check_messy_pair(tidy: str, messy: str, problem: str, nofsm: bool = True) -> str:
    """Decide whether (tidy, messy) is a valid same-behavior pair.

    Returns "ok" (proved equal), "ok_bounded" (no difference within 40 cycles, proof not
    closed; testbench and cell checks still passed), or the first failed check:
    "fails_testbench", "not_equivalent:<differ|error|timeout>", "cells_differ",
    "synth_error". `nofsm` selects the area definition.
    """
    from .equiv import check_equivalence
    from .simulate import run_testbench
    from .synth import measure

    if run_testbench(messy, problem)["status"] != "pass":
        return "fails_testbench"
    eq = check_equivalence(tidy, messy)
    if eq not in ("equal", "bounded"):
        return f"not_equivalent:{eq}"
    a, b = measure(tidy, nofsm=nofsm), measure(messy, nofsm=nofsm)
    if a.get("synth_status") != "ok" or b.get("synth_status") != "ok":
        return "synth_error"
    if a["cells"] != b["cells"]:
        return "cells_differ"
    return "ok" if eq == "equal" else "ok_bounded"
