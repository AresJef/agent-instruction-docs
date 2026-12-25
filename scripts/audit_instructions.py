#!/usr/bin/env python3
"""Deterministic auditor for AI instruction files (SOUL.md, AGENTS.md, SKILL.md).

Pure Python 3.9+ standard library, offline, zero side effects.
Enforces strict --type soul|agents|skill separation and conservative static checks.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
CANONICAL_BASENAME_MAP = {
    "SOUL.md": "soul",
    "AGENTS.md": "agents",
    "CLAUDE.md": "agents",
    "GEMINI.md": "agents",
    "SKILL.md": "skill",
}
NON_MARKDOWN_SUFFIXES = {".yaml", ".yml", ".json", ".toml", ".py", ".sh"}
GENERIC_DIR_NAMES = {"tmp", "temp", "draft", "drafts", "work", "src", "skills"}
KEBAB_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

PRESSURE_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:CRITICAL|MUST|NEVER|ALWAYS|IMPORTANT|MANDATORY|REQUIRED|FORBIDDEN)(?![A-Za-z0-9_])"
)
GFM_ALERT_RE = re.compile(r"^\s*>\s*\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.IGNORECASE)
TECH_CONST_RE = re.compile(
    r"(?i)(?:\b\d{3}\s+FORBIDDEN\b|\bHTTP\s+\d{3}\s+FORBIDDEN\b|\b(?:level|severity)\s*[:=]\s*['\"]?(?:CRITICAL|IMPORTANT)['\"]?)"
)
_QUOTED_SPAN = r"(?:“[^”\n]{1,120}”|\"[^\"\n]{1,120}\"|'[^'\n]{1,120}'|「[^」\n]{1,120}」)"
NEGATION_QUOTED_RE = re.compile(
    r"(?:删除|去掉|避免|不要用|禁用|移除|删掉|avoid|remove|drop|delete|stop\s+using|never\s+use)"
    r"[\s:：]{0,4}" + _QUOTED_SPAN + r"(?:[、,，/或和\s]{1,4}" + _QUOTED_SPAN + r")*",
    re.IGNORECASE,
)
LEGACY_COT_RE = re.compile(
    r"(?i)(?:think\s+step[\s-]+by[\s-]+step|let'?s\s+think\s+step\s+by\s+step|"
    r"一步步思考|请先输出思考过程|先输出思考过程|输出你的推理过程|请写出你的思考步骤)"
)
DYNAMIC_SOUL_RE = re.compile(
    r"(?i)(?:当前进度|本周计划|临时过渡|目前做到|last\s+updated\s+(?:on\s+)?20\d{2}|^\s*(?:[-*+]\s*)?(?:TODO|FIXME)\s*[:：])"
)
REAL_TREE_LINE_RE = re.compile(r"^\s*(?:[│|]\s*)*(?:[├└]──|[+\\|]--)\s*\S+")
PURE_PATH_LINE_RE = re.compile(r"^\s*[\w.@+-]+(?:/[\w.@+-]+)+/?\s*(?:#.*)?$")

NEGATIVE_CLAUSE_RE = re.compile(
    r"(?i)(?:\b(?:do\s+not\s+use|don'?t\s+use|not\s+(?:for|intended\s+for|meant\s+for)|never\s+use(?:\s+for)?|"
    r"do\s+not\s+trigger|skip\s+(?:when|for|if)|avoid\s+(?:using|for)|exclude(?:s|d)?\s+from)\b|"
    r"不适用于|不要用于|不用于|不使用|不负责|不触发|不处理|非用于|禁用(?:于)?|排除|而非)"
    r"(?:[^,，。；;.)）\n]|\.(?=\S))*",
)
POSITIVE_ROUTE_RE = re.compile(
    r"(?i)(?:\b(?:use\s+when|use\s+for|use\s+to|when\s+working|trigger(?:ed)?\s+when|"
    r"(?:draft|refactor|audit|split|validate|create|build|migrate|generate|review|debug|fix|optimize|"
    r"diagnose|design|simplify|deploy|test|write|analyze|plan|sync|clean|check|extract|convert|"
    r"parse|format|manage|inspect|compare|benchmark|harden|document|configure)(?:s|es|ed|ing)?)\b|"
    r"仅在|用于|适用于|时使用|当.{0,16}时|起草|重构|审查|校验|生成|迁移|排查|修复|优化|诊断|"
    r"设计|简化|部署|测试|撰写|分析|规划|同步|清理|检查|提取|转换|管理|对比|加固|编写)"
)
WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]")
RFC3986_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")
REF_LINK_DEF_RE = re.compile(
    r'^\s{0,3}\[([^\]]+)\]:\s*(<[^>]+>|\S+)(?:\s+(?:"[^"\n]*"|\'[^\'\n]*\'|\([^)\n]*\)))?\s*$'
)
SENTENCE_SPLIT_RE = re.compile(r"(?:[。！？!?；;]|\.(?=\s|$))")
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]+")

YAML_KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?:\s+(.*)|\s*)$")
YAML_QUOTED_KEY_RE = re.compile(r"""^(?:"[^"\n]+"|'[^'\n]+')\s*:(?:\s+(.*)|\s*)$""")
YAML_UNSUPPORTED_RE = re.compile(r"^(?:&[A-Za-z0-9_-]+|\*[A-Za-z0-9_-]+|!![A-Za-z0-9_./:-]+)")
BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-]|[1-9][+-]?|[+-][1-9])?$")
BLOCK_SCALAR_BAD_RE = re.compile(r"^[|>](?:0|[+-]0|\d{2,}|[^\s+-].*)$")
YAML_SIMPLE_ESCAPES = {
    "0": "\x00", "a": "\x07", "b": "\x08", "t": "\t", "\t": "\t",
    "n": "\n", "v": "\x0b", "f": "\x0c", "r": "\r", "e": "\x1b",
    " ": " ", '"': '"', "/": "/", "\\": "\\",
    "N": "\u0085", "_": "\u00a0", "L": "\u2028", "P": "\u2029",
}


@dataclass
class Finding:
    severity: str  # "FAIL" | "WARN"
    code: str
    message: str
    line: Optional[int] = None
    file: Optional[str] = None


def add_finding(
    findings: List[Finding],
    severity: str,
    code: str,
    message: str,
    line: Optional[int] = None,
    file: Optional[str] = None,
) -> None:
    findings.append(Finding(severity=severity, code=code, message=message, line=line, file=file))


class CliArgumentParser(argparse.ArgumentParser):
    """Ensure CLI usage/argument errors exit 1 instead of colliding with FAIL exit 2."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"Error: {message}\n")
        raise SystemExit(1)


def normalize_logical_path(logical_path: Path) -> Path:
    raw = str(logical_path if logical_path.is_absolute() else Path.cwd() / logical_path)
    return Path(os.path.normpath(raw))


def is_under_claude_rules(logical_path: Path) -> bool:
    norm = normalize_logical_path(logical_path)
    if norm.suffix.lower() != ".md":
        return False
    parts = norm.parts
    return any(parts[i] == ".claude" and parts[i + 1] == "rules" for i in range(len(parts) - 2))


def validate_canonical_type(file_type: str, logical_path: Path) -> Optional[str]:
    if logical_path.suffix.lower() in NON_MARKDOWN_SUFFIXES:
        return f"Non-Markdown file '{logical_path.name}' cannot be audited directly with --type {file_type}."
    if is_under_claude_rules(logical_path):
        return None if file_type == "agents" else f"Path rule '{logical_path}' under .claude/rules/ requires --type agents."
    expected = CANONICAL_BASENAME_MAP.get(logical_path.name)
    if expected and expected != file_type:
        return f"Canonical file '{logical_path.name}' requires --type {expected} (got --type {file_type})."
    return None


def find_allowed_link_root(file_type: str, logical_path: Path, base_resolved: Path) -> Path:
    """Skill/Soul stay strictly inside parent dir; agents allows same-repo root (.claude parent or .git root)."""
    if file_type != "agents":
        return base_resolved
    norm = normalize_logical_path(logical_path)
    parts = norm.parts
    for i in range(len(parts) - 2):
        if parts[i] == ".claude" and parts[i + 1] == "rules":
            claude_parent = Path(*parts[:i]) if i > 0 else Path(parts[0])
            if claude_parent.is_dir():
                try:
                    return claude_parent.resolve()
                except OSError:
                    break
    cur = base_resolved
    while True:
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return base_resolved


def has_tab_indent(line: str) -> bool:
    return "\t" in line[: len(line) - len(line.lstrip(" \t"))]


def strip_unquoted_comment(val: str) -> str:
    """Strip trailing # comment accurately without letting plain apostrophes enter quote mode."""
    s = val.lstrip()
    if not s:
        return ""
    # Plain scalar (not starting with quote or flow delimiter): '#' at pos 0 or after whitespace starts comment
    if s[0] not in ('"', "'", "[", "{"):
        for idx, ch in enumerate(val):
            if ch == "#" and (idx == 0 or val[idx - 1].isspace()):
                return val[:idx].rstrip()
        return val.rstrip()

    in_s = in_d = esc = False
    for idx, ch in enumerate(val):
        if in_d:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_d = False
        elif in_s:
            if ch == "'":
                if idx + 1 < len(val) and val[idx + 1] == "'":
                    continue
                if idx > 0 and val[idx - 1] == "'":
                    continue
                in_s = False
        else:
            if ch == '"':
                in_d = True
            elif ch == "'":
                in_s = True
            elif ch == "#" and (idx == 0 or val[idx - 1].isspace()):
                return val[:idx].rstrip()
    return val.rstrip()


def parse_quoted_scalar(raw: str) -> Tuple[Optional[str], str]:
    """Parse single-line YAML quoted scalar with strict YAML 1.2 escape validation."""
    if not raw or raw[0] not in ('"', "'"):
        return None, "invalid"
    q, out, i, n = raw[0], [], 1, len(raw)
    if q == '"':
        while i < n:
            ch = raw[i]
            if ch == "\\":
                if i + 1 >= n:
                    return None, "invalid"
                nxt = raw[i + 1]
                if nxt in YAML_SIMPLE_ESCAPES:
                    out.append(YAML_SIMPLE_ESCAPES[nxt])
                    i += 2
                elif nxt in ("x", "u", "U"):
                    hex_len = {"x": 2, "u": 4, "U": 8}[nxt]
                    hx = raw[i + 2 : i + 2 + hex_len]
                    if len(hx) != hex_len or not re.fullmatch(r"[0-9A-Fa-f]+", hx):
                        return None, "invalid"
                    out.append(chr(int(hx, 16)))
                    i += 2 + hex_len
                else:
                    return None, "invalid"
            elif ch == '"':
                trailing = raw[i + 1 :].strip()
                if trailing and not trailing.startswith("#"):
                    return None, "invalid"
                return "".join(out), "ok"
            else:
                out.append(ch)
                i += 1
        return None, "multiline_or_unclosed"

    while i < n:
        if raw[i] == "'":
            if i + 1 < n and raw[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            trailing = raw[i + 1 :].strip()
            if trailing and not trailing.startswith("#"):
                return None, "invalid"
            return "".join(out), "ok"
        out.append(raw[i])
        i += 1
    return None, "multiline_or_unclosed"


def _ends_with_unescaped_quote(text: str, quote_char: str) -> bool:
    if not text.endswith(quote_char):
        return False
    if quote_char == "'":
        # Count trailing single quotes: odd count closes, even count are escaped '' pairs
        cnt = 0
        for ch in reversed(text):
            if ch == "'":
                cnt += 1
            else:
                break
        return cnt % 2 == 1
    # Double quote: count preceding backslashes; even count means quote is unescaped
    bs = 0
    for ch in reversed(text[:-1]):
        if ch == "\\":
            bs += 1
        else:
            break
    return bs % 2 == 0


def _skip_indented_block(yaml_lines: List[str], start: int, min_indent: int, base_line: int, fl: str, findings: List[Finding], fail_code: str) -> Tuple[int, bool]:
    """Advance past lines strictly more indented than min_indent; return (next_idx, ok)."""
    k, n = start, len(yaml_lines)
    while k < n:
        cur = yaml_lines[k]
        if not cur.strip() or cur.lstrip().startswith("#"):
            k += 1
            continue
        if has_tab_indent(cur):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, fl)
            return k, False
        if len(cur) - len(cur.lstrip(" ")) <= min_indent:
            break
        k += 1
    return k, True


def _parse_block_scalar(
    yaml_lines: List[str], header: str, start: int, parent_indent: int, base_line: int, fl: str, findings: List[Finding], fail_code: str
) -> Tuple[Optional[str], int, bool]:
    """Parse YAML | / > block scalar with indent validation."""
    if BLOCK_SCALAR_BAD_RE.match(header) or not BLOCK_SCALAR_RE.match(header):
        add_finding(findings, "FAIL", fail_code, f"Invalid YAML block scalar header '{header}'.", base_line + start - 1, fl)
        return None, start, False
    m_digit = re.search(r"([1-9])", header)
    explicit_indent = (parent_indent + int(m_digit.group(1))) if m_digit else None
    blk: List[str] = []
    blk_ind: Optional[int] = explicit_indent
    k, n = start, len(yaml_lines)
    while k < n:
        cur = yaml_lines[k]
        if not cur.strip():
            blk.append("")
            k += 1
            continue
        if has_tab_indent(cur):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, fl)
            return None, k, False
        c_ind = len(cur) - len(cur.lstrip(" "))
        if c_ind <= parent_indent:
            break
        if blk_ind is None:
            blk_ind = c_ind
        elif c_ind < blk_ind:
            add_finding(findings, "FAIL", fail_code, "Invalid block scalar indentation (less indented than opening line).", base_line + k, fl)
            return None, k, False
        blk.append(cur[blk_ind:])
        k += 1
    while blk and blk[-1] == "":
        blk.pop()
    val = " ".join(ln.strip() for ln in blk if ln.strip()) if header[0] == ">" else "\n".join(blk)
    return val, k, True


def _parse_flow_collection(
    yaml_lines: List[str], start: int, key: str, raw_first: str, base_line: int, fl: str, findings: List[Finding], fail_code: str
) -> Tuple[Any, int, bool, bool]:
    """Parse single-line or multiline flow sequence/mapping; returns (val, next_idx, ok, unverified)."""
    open_ch = raw_first[0]
    close_ch = "]" if open_ch == "[" else "}"
    buf = raw_first
    k, n = start, len(yaml_lines)
    multiline = False

    def scan_balance(text: str) -> Tuple[int, bool, bool]:
        depth, in_s, in_d, esc = 0, False, False, False
        for idx, ch in enumerate(text):
            if in_d:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_d = False
            elif in_s:
                if ch == "'":
                    if idx + 1 < len(text) and text[idx + 1] == "'":
                        continue
                    if idx > 0 and text[idx - 1] == "'":
                        continue
                    in_s = False
            else:
                if ch == '"':
                    in_d = True
                elif ch == "'":
                    in_s = True
                elif ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
        return depth, in_s or in_d, depth < 0

    depth, unclosed_q, neg = scan_balance(buf)
    while depth > 0 and k + 1 < n:
        k += 1
        multiline = True
        nxt = yaml_lines[k]
        if has_tab_indent(nxt):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, fl)
            return None, k, False, False
        buf += "\n" + strip_unquoted_comment(nxt)
        depth, unclosed_q, neg = scan_balance(buf)

    if neg or depth != 0 or unclosed_q:
        add_finding(findings, "FAIL", fail_code, f"Unclosed or malformed flow collection on '{key}'.", base_line + start, fl)
        return None, k + 1, False, False

    if open_ch == "{" or multiline:
        add_finding(findings, "WARN", "YAML_UNVERIFIED", f"Flow collection on '{key}' outside stdlib subset; verify with full YAML parser.", base_line + start, fl)
        return ({} if open_ch == "{" else []), k + 1, True, True

    # Single-line flow sequence [...] with quote-aware comma splitting
    inner = buf[1:-1].strip()
    if not inner:
        return [], k + 1, True, False
    items: List[str] = []
    cur_tok: List[str] = []
    in_s = in_d = esc = False
    for idx, ch in enumerate(inner):
        if in_d:
            cur_tok.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_d = False
        elif in_s:
            cur_tok.append(ch)
            if ch == "'":
                in_s = False
        else:
            if ch == '"':
                in_d = True
                cur_tok.append(ch)
            elif ch == "'":
                in_s = True
                cur_tok.append(ch)
            elif ch == ",":
                items.append("".join(cur_tok).strip())
                cur_tok = []
            else:
                cur_tok.append(ch)
    items.append("".join(cur_tok).strip())

    parsed_items: List[str] = []
    for it in items:
        if not it:
            continue
        if it[0] in ('"', "'"):
            pv, st = parse_quoted_scalar(it)
            if st != "ok":
                add_finding(findings, "FAIL", fail_code, f"Malformed quoted item in flow list '{key}'.", base_line + start, fl)
                return None, k + 1, False, False
            parsed_items.append(pv or "")
        elif it[0] in ("*", "&", "["):
            add_finding(findings, "FAIL", fail_code, f"Unquoted special token '{it[:30]}' in flow list '{key}'.", base_line + start, fl)
            return None, k + 1, False, False
        else:
            parsed_items.append(it)
    return parsed_items, k + 1, True, False


def _parse_block_sequence(
    yaml_lines: List[str], start: int, seq_indent: int, key: str, base_line: int, fl: str, findings: List[Finding], fail_code: str
) -> Tuple[Optional[List[str]], int, bool, bool]:
    seq: List[str] = []
    unverified = False
    k, n = start, len(yaml_lines)
    while k < n:
        cur = yaml_lines[k]
        if not cur.strip() or cur.lstrip().startswith("#"):
            k += 1
            continue
        if has_tab_indent(cur):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, fl)
            return None, k, False, False
        c_ind, c_str = len(cur) - len(cur.lstrip(" ")), cur.strip()
        if c_ind < seq_indent:
            break
        if c_ind == seq_indent and (c_str == "-" or c_str.startswith("- ")):
            iv = strip_unquoted_comment(c_str[1:].strip())
            if iv and iv[0] in ('"', "'"):
                pv, st = parse_quoted_scalar(iv)
                if st != "ok":
                    add_finding(findings, "FAIL", fail_code, f"Unclosed/malformed quoted list item under '{key}'.", base_line + k, fl)
                    return None, k, False, False
                seq.append(pv or "")
            elif iv and iv[0] in ("*", "&"):
                add_finding(findings, "FAIL", fail_code, f"Unquoted YAML alias/anchor token '{iv[:30]}' under '{key}'; wrap globs in quotes.", base_line + k, fl)
                return None, k, False, False
            else:
                seq.append(iv)
            k += 1
        elif c_ind > seq_indent:
            # Indented continuation or nested object inside sequence item
            add_finding(findings, "WARN", "YAML_UNVERIFIED", f"Nested sequence structure under '{key}' outside stdlib subset.", base_line + k, fl)
            unverified = True
            k, ok = _skip_indented_block(yaml_lines, k, seq_indent, base_line, fl, findings, fail_code)
            if not ok:
                return None, k, False, False
        else:
            break
    return seq, k, True, unverified


def _parse_nested_mapping(
    yaml_lines: List[str], start: int, child_ind: int, parent_key: str, base_line: int, fl: str, findings: List[Finding], fail_code: str
) -> Tuple[Optional[Dict[str, Any]], int, bool, bool]:
    """Parse 1-level nested mapping with strict sibling indentation tracking (prevents 3-level flattening)."""
    sub: Dict[str, Any] = {}
    unverified = False
    k, n = start, len(yaml_lines)
    while k < n:
        cur = yaml_lines[k]
        if not cur.strip() or cur.lstrip().startswith("#"):
            k += 1
            continue
        if has_tab_indent(cur):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, fl)
            return None, k, False, False
        c_ind = len(cur) - len(cur.lstrip(" "))
        if c_ind == 0:
            break
        if c_ind != child_ind:
            add_finding(findings, "FAIL", fail_code, f"Misaligned nested YAML indentation under '{parent_key}'.", base_line + k, fl)
            return None, k, False, False

        c_str = cur.strip()
        sm = YAML_KEY_RE.match(c_str)
        if not sm:
            if YAML_QUOTED_KEY_RE.match(c_str):
                add_finding(findings, "WARN", "YAML_UNVERIFIED", f"Quoted nested YAML key under '{parent_key}' outside stdlib subset.", base_line + k, fl)
                unverified = True
                k, ok = _skip_indented_block(yaml_lines, k + 1, child_ind, base_line, fl, findings, fail_code)
                if not ok:
                    return None, k, False, False
                continue
            add_finding(findings, "FAIL", fail_code, f"Malformed nested YAML mapping line under '{parent_key}': {c_str[:50]}", base_line + k, fl)
            return None, k, False, False

        sk = sm.group(1)
        sv = strip_unquoted_comment((sm.group(2) or "").strip())
        if sk in sub:
            add_finding(findings, "FAIL", "DUPLICATE_KEY", f"Duplicate nested YAML key '{parent_key}.{sk}'.", base_line + k, fl)
            return None, k, False, False

        if not sv:
            sub[sk] = ""
            k, ok = _skip_indented_block(yaml_lines, k + 1, child_ind, base_line, fl, findings, fail_code)
            if not ok:
                return None, k, False, False
            continue
        if sv[0] in ("|", ">"):
            bval, k, ok = _parse_block_scalar(yaml_lines, sv, k + 1, child_ind, base_line, fl, findings, fail_code)
            if not ok:
                return None, k, False, False
            sub[sk] = bval or ""
            continue
        if sv[0] in ('"', "'"):
            pv, st = parse_quoted_scalar(sv)
            if st != "ok":
                add_finding(findings, "FAIL", fail_code, f"Unclosed/malformed quoted scalar for '{parent_key}.{sk}'.", base_line + k, fl)
                return None, k, False, False
            sub[sk] = pv
            k += 1
            continue
        if sv[0] in ("[", "{"):
            fv, k, ok, fv_unv = _parse_flow_collection(yaml_lines, k, f"{parent_key}.{sk}", sv, base_line, fl, findings, fail_code)
            if not ok:
                return None, k, False, False
            sub[sk] = fv
            unverified = unverified or fv_unv
            continue
        if ": " in sv or sv.endswith(":"):
            add_finding(findings, "FAIL", fail_code, f"Unquoted colon in plain scalar '{parent_key}.{sk}'.", base_line + k, fl)
            return None, k, False, False
        sub[sk] = sv
        k += 1
    return sub, k, True, unverified


def parse_yaml_lines(
    yaml_lines: List[str], base_line: int, file_label: str, findings: List[Finding], fail_code: str = "INVALID_FRONTMATTER"
) -> Tuple[Optional[Dict[str, Any]], set]:
    """Conservative strict-subset YAML mapping parser with YAML_UNVERIFIED support."""
    data: Dict[str, Any] = {}
    unverified: set = set()
    n, i = len(yaml_lines), 0

    while i < n:
        raw, line_no = yaml_lines[i], base_line + i
        if not raw.strip() or raw.lstrip().startswith("#"):
            i += 1
            continue
        if has_tab_indent(raw):
            add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", line_no, file_label)
            return None, unverified
        if len(raw) - len(raw.lstrip(" ")) != 0:
            add_finding(findings, "FAIL", fail_code, "Unexpected indented line at top level.", line_no, file_label)
            return None, unverified

        stripped = raw.strip()
        if stripped.startswith("<<:"):
            add_finding(findings, "WARN", "YAML_UNVERIFIED", "YAML merge key ('<<:') outside stdlib subset.", line_no, file_label)
            i += 1
            continue

        m = YAML_KEY_RE.match(stripped)
        if not m:
            if YAML_QUOTED_KEY_RE.match(stripped):
                add_finding(findings, "WARN", "YAML_UNVERIFIED", "Quoted top-level YAML key outside stdlib subset.", line_no, file_label)
                i, ok = _skip_indented_block(yaml_lines, i + 1, 0, base_line, file_label, findings, fail_code)
                if not ok:
                    return None, unverified
                continue
            add_finding(findings, "FAIL", fail_code, f"Malformed top-level YAML line (missing 'key: value'): {stripped[:60]}", line_no, file_label)
            return None, unverified

        key = m.group(1)
        val = strip_unquoted_comment((m.group(2) or "").strip())
        if key in data:
            add_finding(findings, "FAIL", "DUPLICATE_KEY", f"Duplicate top-level YAML key '{key}'.", line_no, file_label)
            return None, unverified

        if not val:
            j = i + 1
            while j < n and (not yaml_lines[j].strip() or yaml_lines[j].lstrip().startswith("#")):
                j += 1
            if j >= n:
                data[key], i = "", j
                continue
            if has_tab_indent(yaml_lines[j]):
                add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + j, file_label)
                return None, unverified
            nxt_ind = len(yaml_lines[j]) - len(yaml_lines[j].lstrip(" "))
            nxt_str = yaml_lines[j].strip()
            if nxt_str == "-" or nxt_str.startswith("- "):
                seq, i, ok, seq_unv = _parse_block_sequence(yaml_lines, j, nxt_ind, key, base_line, file_label, findings, fail_code)
                if not ok:
                    return None, unverified
                data[key] = seq
                if seq_unv:
                    unverified.add(key)
                continue
            if nxt_ind > 0:
                sub, i, ok, sub_unv = _parse_nested_mapping(yaml_lines, j, nxt_ind, key, base_line, file_label, findings, fail_code)
                if not ok:
                    return None, unverified
                data[key] = sub
                if sub_unv:
                    unverified.add(key)
                continue
            data[key], i = "", j
            continue

        if YAML_UNSUPPORTED_RE.match(val):
            add_finding(findings, "WARN", "YAML_UNVERIFIED", f"YAML anchor/alias/tag on '{key}' outside stdlib subset.", line_no, file_label)
            data[key] = val
            unverified.add(key)
            i, ok = _skip_indented_block(yaml_lines, i + 1, 0, base_line, file_label, findings, fail_code)
            if not ok:
                return None, unverified
            continue

        if val[0] in ("|", ">"):
            bval, i, ok = _parse_block_scalar(yaml_lines, val, i + 1, 0, base_line, file_label, findings, fail_code)
            if not ok:
                return None, unverified
            data[key] = bval or ""
            continue

        if val[0] in ("[", "{"):
            fv, i, ok, fv_unv = _parse_flow_collection(yaml_lines, i, key, val, base_line, file_label, findings, fail_code)
            if not ok:
                return None, unverified
            data[key] = fv
            if fv_unv:
                unverified.add(key)
            continue

        if val[0] in ('"', "'"):
            q = val[0]
            pv, st = parse_quoted_scalar(val)
            if st == "ok":
                data[key], i = pv, i + 1
                continue
            if st == "multiline_or_unclosed":
                closed_at, k = None, i + 1
                while k < n:
                    cur = yaml_lines[k]
                    if not cur.strip():
                        k += 1
                        continue
                    if has_tab_indent(cur):
                        add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, file_label)
                        return None, unverified
                    if len(cur) - len(cur.lstrip(" ")) == 0:
                        break
                    cc = strip_unquoted_comment(cur.strip())
                    if _ends_with_unescaped_quote(cc, q):
                        closed_at = k
                        break
                    k += 1
                if closed_at is not None:
                    add_finding(findings, "WARN", "YAML_UNVERIFIED", f"Multiline quoted scalar on '{key}' outside stdlib subset.", line_no, file_label)
                    unverified.add(key)
                    data[key], i = val, closed_at + 1
                    continue
            add_finding(findings, "FAIL", fail_code, f"Unclosed or malformed quoted scalar for '{key}'.", line_no, file_label)
            return None, unverified

        # Plain scalar (support legal YAML indented multiline plain continuation)
        if ": " in val or val.endswith(":"):
            add_finding(findings, "FAIL", fail_code, f"Unquoted ': ' or trailing ':' in plain scalar '{key}'. Wrap in quotes.", line_no, file_label)
            return None, unverified
        parts_val = [val]
        k = i + 1
        while k < n:
            cur = yaml_lines[k]
            if not cur.strip():
                k += 1
                continue
            if has_tab_indent(cur):
                add_finding(findings, "FAIL", fail_code, "Tab indentation is invalid in YAML.", base_line + k, file_label)
                return None, unverified
            if len(cur) - len(cur.lstrip(" ")) == 0:
                break
            cont = strip_unquoted_comment(cur.strip())
            if cont:
                if ": " in cont or cont.endswith(":"):
                    add_finding(findings, "FAIL", fail_code, f"Unquoted colon in plain scalar continuation for '{key}'.", base_line + k, file_label)
                    return None, unverified
                parts_val.append(cont)
            k += 1
        data[key] = " ".join(parts_val)
        i = k

    return data, unverified


def extract_frontmatter(
    file_type: str, lines: List[str], file_label: str, findings: List[Finding]
) -> Tuple[Optional[Dict[str, Any]], set, int, bool]:
    """Extract frontmatter. For optional-frontmatter types (soul/agents), a lone top '---' is treated as HR."""
    if not lines or lines[0].rstrip() != "---":
        return None, set(), 0, False
    end_idx = next((idx for idx in range(1, len(lines)) if lines[idx].rstrip() == "---"), None)
    if end_idx is None:
        if file_type != "skill":
            return None, set(), 0, False
        add_finding(findings, "FAIL", "INVALID_FRONTMATTER", "Frontmatter opening '---' has no zero-indent closing '---'.", 1, file_label)
        return None, set(), 0, True
    fm, unv = parse_yaml_lines(lines[1:end_idx], 2, file_label, findings)
    return fm, unv, end_idx + 1, True


def split_markdown_body(
    lines: List[str], body_start: int, file_label: str, findings: List[Finding]
) -> Tuple[List[Tuple[int, str]], List[List[Tuple[int, str]]]]:
    """Strip CommonMark fenced blocks (including blockquote/list-indented fences), indented code, and HTML comments."""
    prose: List[Tuple[int, str]] = []
    fenced_blocks: List[List[Tuple[int, str]]] = []
    in_fence = in_comment = False
    f_prefix, f_char, f_len, f_open_ln, cur_fence, prev_blank = "", "", 0, 0, [], True

    for idx in range(body_start, len(lines)):
        ln, line = idx + 1, lines[idx]
        if in_fence:
            if f_prefix.startswith(">"):
                rem = line[len(f_prefix) :] if line.startswith(f_prefix) else (line.lstrip("> ") if line.lstrip().startswith(">") else None)
                if rem is None:
                    # Blockquote ended without explicit close
                    fenced_blocks.append(cur_fence)
                    cur_fence, in_fence, prev_blank = [], False, True
                else:
                    mc = re.match(r"^\s{0,3}(`{3,}|~{3,})\s*$", rem)
                    if mc and mc.group(1)[0] == f_char and len(mc.group(1)) >= f_len:
                        fenced_blocks.append(cur_fence)
                        cur_fence, in_fence, prev_blank = [], False, True
                    else:
                        cur_fence.append((ln, rem))
                    continue
            else:
                mc = re.match(r"^\s*(`{3,}|~{3,})\s*$", line)
                if mc and mc.group(1)[0] == f_char and len(mc.group(1)) >= f_len:
                    fenced_blocks.append(cur_fence)
                    cur_fence, in_fence, prev_blank = [], False, True
                else:
                    cur_fence.append((ln, line))
                continue

        if in_comment:
            if "-->" in line:
                after = line.split("-->", 1)[1]
                in_comment = False
                if after.strip():
                    prose.append((ln, after))
            continue

        # Blockquote-prefixed or list-indented fenced block opening
        mo_bq = re.match(r"^(\s*(?:>\s*)+)(`{3,}|~{3,})(.*)$", line)
        if mo_bq and (mo_bq.group(2)[0] == "~" or "`" not in mo_bq.group(3)):
            in_fence, f_prefix, f_char, f_len, f_open_ln, cur_fence = True, mo_bq.group(1), mo_bq.group(2)[0], len(mo_bq.group(2)), ln, []
            continue

        mo = re.match(r"^(\s*)(`{3,}|~{3,})(.*)$", line)
        if mo and (mo.group(2)[0] == "~" or "`" not in mo.group(3)):
            # Accept <=3 leading spaces always, or list-indented fence when not preceded by blank line
            if len(mo.group(1)) <= 3 or not prev_blank:
                in_fence, f_prefix, f_char, f_len, f_open_ln, cur_fence = True, "", mo.group(2)[0], len(mo.group(2)), ln, []
                continue

        if prev_blank and (line.startswith("    ") or line.startswith("\t")) and line.strip():
            continue

        # Strip inline/multi-line HTML comments outside code blocks
        cleaned_line = re.sub(r"<!--.*?-->", lambda m: " " * len(m.group(0)), line)
        if "<!--" in cleaned_line:
            before = cleaned_line.split("<!--", 1)[0]
            in_comment = True
            prev_blank = not before.strip()
            if before.strip():
                prose.append((ln, before))
            continue

        prev_blank = not cleaned_line.strip()
        prose.append((ln, cleaned_line))

    if in_fence:
        add_finding(findings, "WARN", "MARKDOWN_UNVERIFIED", "Unclosed fenced code block detected.", f_open_ln or body_start + 1, file_label)
        fenced_blocks.append(cur_fence)
    return prose, fenced_blocks


def mask_inline_code_paragraphs(prose_lines: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    """Mask CommonMark multi-backtick code spans per paragraph, splitting at list items and skipping escaped backticks."""
    list_item_re = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")

    def is_hard_break(text: str) -> bool:
        s = text.strip()
        return not s or s.startswith(("#", ">", "|")) or bool(re.match(r"^(?:[-*_]\s*){3,}$", s))

    groups: List[List[Tuple[int, str]]] = []
    cur: List[Tuple[int, str]] = []
    for item in prose_lines:
        ln, text = item
        if is_hard_break(text):
            if cur:
                groups.append(cur)
                cur = []
            groups.append([item])
        elif list_item_re.match(text):
            if cur:
                groups.append(cur)
            cur = [item]
        elif cur and ln != cur[-1][0] + 1:
            groups.append(cur)
            cur = [item]
        else:
            cur.append(item)
    if cur:
        groups.append(cur)

    masked: List[Tuple[int, str]] = []
    for grp in groups:
        chars = list("\n".join(t for _, t in grp))
        pos, total = 0, len(chars)
        while pos < total:
            if chars[pos] == "\\" and pos + 1 < total and chars[pos + 1] == "`":
                pos += 2
                continue
            if chars[pos] == "`":
                end_o = pos
                while end_o < total and chars[end_o] == "`":
                    end_o += 1
                tlen, srch, close_s = end_o - pos, end_o, None
                while srch < total:
                    if chars[srch] == "`":
                        ce = srch
                        while ce < total and chars[ce] == "`":
                            ce += 1
                        if ce - srch == tlen:
                            close_s = srch
                            break
                        srch = ce
                    else:
                        srch += 1
                if close_s is not None:
                    for k in range(pos, close_s + tlen):
                        if chars[k] != "\n":
                            chars[k] = " "
                    pos = close_s + tlen
                    continue
                pos = end_o
            else:
                pos += 1
        for (ln, _), mt in zip(grp, "".join(chars).split("\n")):
            masked.append((ln, mt))
    return masked


def mask_bad_table_cells(masked_lines: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    out, bad_cols, in_table = [], set(), False
    sep_re = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$")
    bad_hdr_re = re.compile(r"(?i)\b(?:bad|wrong|anti-pattern)\b|反例|旧写法|旧模型|错误(?:写法|示例|示范)")
    for idx, (ln, text) in enumerate(masked_lines):
        st = text.strip()
        if st.startswith("|") and st.endswith("|") and "|" in st[1:-1]:
            cells = re.split(r"(?<!\\)\|", st[1:-1])
            if not in_table and idx + 1 < len(masked_lines) and sep_re.match(masked_lines[idx + 1][1]):
                in_table = True
                bad_cols = {ci for ci, c in enumerate(cells) if bad_hdr_re.search(c)}
                out.append((ln, text))
                continue
            if in_table and bad_cols and not sep_re.match(st):
                out.append((ln, "|" + "|".join(" " * len(c) if ci in bad_cols else c for ci, c in enumerate(cells)) + "|"))
                continue
        else:
            in_table, bad_cols = False, set()
        out.append((ln, text))
    return out


def _is_valid_md_title(rest: str) -> bool:
    s = rest.strip()
    if not s:
        return True
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return True
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return True
    if len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        return True
    return False


def extract_markdown_links(line: str) -> List[str]:
    """Extract CommonMark inline link destinations, respecting backslash escapes and strict optional titles."""
    targets, n, i = [], len(line), 0
    while i < n:
        if line[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if line[i] != "[":
            i += 1
            continue
        j, depth_b = i + 1, 1
        while j < n and depth_b > 0:
            if line[j] == "\\" and j + 1 < n:
                j += 2
                continue
            depth_b += 1 if line[j] == "[" else (-1 if line[j] == "]" else 0)
            j += 1
        if depth_b == 0 and j < n and line[j] == "(":
            k = j + 1
            while k < n and line[k].isspace():
                k += 1
            if k < n and line[k] == "<":
                end_a = line.find(">", k + 1)
                if end_a != -1:
                    cp = line.find(")", end_a + 1)
                    if cp != -1 and _is_valid_md_title(line[end_a + 1 : cp]):
                        targets.append(line[k + 1 : end_a].strip())
                        i = cp + 1
                        continue
            start, depth_p = k, 0
            while k < n:
                if line[k] == "\\" and k + 1 < n:
                    k += 2
                    continue
                if line[k] == "(":
                    depth_p += 1
                elif line[k] == ")":
                    if depth_p == 0:
                        break
                    depth_p -= 1
                elif line[k].isspace() and depth_p == 0:
                    break
                k += 1
            dest, cp = line[start:k].strip(), k
            while cp < n and line[cp] != ")":
                cp += 2 if (line[cp] == "\\" and cp + 1 < n) else 1
            if cp < n and line[cp] == ")" and dest and _is_valid_md_title(line[k:cp]):
                unescaped = re.sub(r"\\([()\\])", r"\1", dest)
                targets.append(unescaped)
                i = cp + 1
                continue
        i += 1
    return targets


def check_contained_path(base_dir: Path, allowed_root: Path, rel_parts: Sequence[str]) -> Tuple[str, Optional[Path]]:
    """Walk path segments from base_dir, verifying containment within allowed_root and real existence.

    Returns (status, resolved_path) where status in {'ok', 'missing', 'escaped', 'error'}.
    """
    try:
        cur = base_dir
        for part in rel_parts:
            if part in ("", "."):
                continue
            nxt = cur / part
            if nxt.is_symlink():
                real_nxt = nxt.resolve()
                real_nxt.relative_to(allowed_root)
                if not real_nxt.exists():
                    return "missing", None
                cur = real_nxt
            else:
                if part == "..":
                    parent_nxt = cur.parent
                    parent_nxt.resolve().relative_to(allowed_root)
                    cur = parent_nxt
                elif not nxt.exists():
                    return "missing", None
                else:
                    cur = nxt
        cur.resolve().relative_to(allowed_root)
        if not cur.exists():
            return "missing", None
        return "ok", cur
    except ValueError:
        return "escaped", None
    except (OSError, RuntimeError):
        return "error", None


def check_links(
    file_type: str, logical_path: Path, masked_lines: List[Tuple[int, str]], file_label: str, findings: List[Finding]
) -> None:
    base_dir = logical_path.parent
    base_exists = base_dir.is_dir()
    base_resolved = base_dir.resolve() if base_exists else None
    allowed_root = find_allowed_link_root(file_type, logical_path, base_resolved) if base_resolved else None

    for ln, line in masked_lines:
        targets = extract_markdown_links(line)
        rm = REF_LINK_DEF_RE.match(line)
        if rm:
            raw_ref = rm.group(2).strip()
            targets.append(raw_ref[1:-1].strip() if raw_ref.startswith("<") and raw_ref.endswith(">") else raw_ref)
        for target in targets:
            if not target or target.startswith(("#", "//")):
                continue
            # Check Windows drive paths BEFORE URI scheme check!
            if WIN_DRIVE_RE.match(target):
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Absolute path link not probed: {target}", ln, file_label)
                continue
            if RFC3986_SCHEME_RE.match(target):
                continue
            clean = target.split("#", 1)[0].split("?", 1)[0].strip()
            if not clean:
                continue
            decoded = urllib.parse.unquote(clean)
            if any(ch in decoded for ch in ("<", ">", "{", "}")):
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Template link skipped: {clean}", ln, file_label)
                continue
            if decoded.startswith("/") or WIN_DRIVE_RE.match(decoded):
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Absolute path link not probed: {clean}", ln, file_label)
                continue
            if not base_exists or base_resolved is None or allowed_root is None:
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Base directory '{base_dir}' absent; link not verified: {clean}", ln, file_label)
                continue

            norm_rel = Path(os.path.normpath(decoded))
            if norm_rel.is_absolute():
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Absolute path link not probed: {clean}", ln, file_label)
                continue

            status, _ = check_contained_path(base_resolved, allowed_root, norm_rel.parts)
            if status == "escaped":
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Relative link escapes allowed root and was not probed: {clean}", ln, file_label)
            elif status == "error":
                add_finding(findings, "WARN", "LINK_UNVERIFIED", f"Link target could not be verified safely (path/symlink error): {clean}", ln, file_label)
            elif status == "missing":
                add_finding(findings, "FAIL", "BROKEN_RELATIVE_LINK", f"Relative link target does not exist: {clean}", ln, file_label)


def count_text_metrics(text: str) -> Tuple[int, int, int]:
    cjk, aw = len(CJK_RE.findall(text)), len(ASCII_WORD_RE.findall(text))
    return cjk, aw, int(round(cjk * 1.0 + aw * 1.3))


def check_overlong_sentences(masked_lines: List[Tuple[int, str]], file_label: str, findings: List[Finding]) -> int:
    max_est, first = 0, None
    for ln, line in masked_lines:
        st = line.strip()
        if not st or st.startswith(("|", "#", ">")):
            continue
        clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", st)
        for seg in SENTENCE_SPLIT_RE.split(clean):
            if not seg.strip():
                continue
            _, _, est = count_text_metrics(seg.strip())
            max_est = max(max_est, est)
            if est > 260 and first is None:
                first = (ln, est)
    if first is not None:
        add_finding(findings, "WARN", "OVERLONG_SENTENCE", f"Sentence ~{first[1]} est_tokens (>260); split nested clauses.", first[0], file_label)
    return max_est


def check_common_heuristics(heuristic_lines: List[Tuple[int, str]], file_label: str, findings: List[Finding]) -> None:
    pressure: List[Tuple[int, str]] = []
    for ln, line in heuristic_lines:
        if GFM_ALERT_RE.match(line):
            continue
        cleaned = TECH_CONST_RE.sub(lambda m: " " * len(m.group(0)), NEGATION_QUOTED_RE.sub(lambda m: " " * len(m.group(0)), line))
        pressure.extend((ln, m.group(0)) for m in PRESSURE_WORD_RE.finditer(cleaned))
        for m in LEGACY_COT_RE.finditer(cleaned):
            add_finding(findings, "WARN", "LEGACY_COT_PROMPT", f"Legacy CoT phrase '{m.group(0)}'; rely on native thinking controls.", ln, file_label)
    if len(pressure) >= 4:
        sample = ", ".join(f"L{ln}:{w}" for ln, w in pressure[:5])
        add_finding(findings, "WARN", "ALL_CAPS_PRESSURE", f"Found {len(pressure)} ALL-CAPS pressure tokens ({sample}); use calm declarative phrasing.", pressure[0][0], file_label)


def check_soul(has_fm: bool, body_ne: int, body_est: int, h_lines: List[Tuple[int, str]], fl: str, findings: List[Finding]) -> None:
    if has_fm and body_ne == 0:
        add_finding(findings, "WARN", "EMPTY_BODY", "SOUL file has frontmatter but no body content.", file=fl)
    if body_ne > 120 or body_est > 2500:
        add_finding(findings, "WARN", "SOUL_VOLUME", f"SOUL body heavy ({body_ne} non-empty lines, ~{body_est} est_tokens).", file=fl)
    for ln, line in h_lines:
        if DYNAMIC_SOUL_RE.search(NEGATION_QUOTED_RE.sub(lambda m: " " * len(m.group(0)), line)):
            add_finding(findings, "WARN", "SOUL_DYNAMIC_STATE", "Possible dynamic progress/temporary status marker in SOUL file.", ln, fl)


def check_agents(has_fm: bool, body_ne: int, body_est: int, prose: List[Tuple[int, str]], fences: List[List[Tuple[int, str]]], fl: str, findings: List[Finding]) -> None:
    if has_fm and body_ne == 0:
        add_finding(findings, "WARN", "EMPTY_BODY", "Rule file has frontmatter but no body instructions.", file=fl)
    if body_ne > 150 or body_est > 3000:
        add_finding(findings, "WARN", "AGENTS_VOLUME", f"AGENTS/CLAUDE/GEMINI body heavy ({body_ne} non-empty lines, ~{body_est} est_tokens).", file=fl)
    trees = [ln for ln, t in prose if REAL_TREE_LINE_RE.match(t)]
    for blk in fences:
        bt = [ln for ln, t in blk if REAL_TREE_LINE_RE.match(t)]
        trees.extend(bt)
        paths = [ln for ln, t in blk if PURE_PATH_LINE_RE.match(t)]
        if len(paths) >= 12 and len(bt) < 6:
            add_finding(findings, "WARN", "AGENTS_REPO_TREE_BLOAT", f"Fenced block has {len(paths)} pure directory-path lines; avoid full repo summaries.", paths[0], fl)
            return
    if len(trees) >= 6:
        add_finding(findings, "WARN", "AGENTS_REPO_TREE_BLOAT", f"Detected {len(trees)} directory-tree lines; avoid full repo tree summaries.", trees[0], fl)


def check_skill(
    lp: Path, fm: Optional[Dict[str, Any]], unv: set, has_fm: bool, body_ne: int, body_est: int, pkg_check: bool, fl: str, findings: List[Finding]
) -> Tuple[Optional[int], Optional[int]]:
    if not has_fm:
        add_finding(findings, "FAIL", "MISSING_FRONTMATTER", "SKILL.md must start with zero-indent YAML frontmatter ('---').", 1, fl)
        return None, None
    if fm is None:
        return None, None
    if body_ne == 0:
        add_finding(findings, "FAIL", "EMPTY_BODY", "SKILL.md has frontmatter but no body content.", file=fl)

    name_str: Optional[str] = None
    desc_chars: Optional[int] = None
    desc_est: Optional[int] = None
    if "name" not in unv:
        nr = fm.get("name")
        if isinstance(nr, (list, dict)):
            add_finding(findings, "FAIL", "NON_STRING_FIELD", "Frontmatter 'name' must be a string scalar.", 1, fl)
        elif not str(nr or "").strip():
            add_finding(findings, "FAIL", "MISSING_SKILL_NAME", "Frontmatter missing non-empty 'name'.", 1, fl)
        else:
            name_str = str(nr).strip()
            if len(name_str) > 64 or not KEBAB_NAME_RE.fullmatch(name_str):
                add_finding(findings, "WARN", "SKILL_NAME_STYLE", f"Skill name '{name_str}' should be lowercase kebab-case (<=64 chars).", 1, fl)
            if lp.name == "SKILL.md":
                abs_parent = normalize_logical_path(lp).parent.name
                if abs_parent and abs_parent.lower() not in GENERIC_DIR_NAMES and abs_parent != name_str:
                    add_finding(findings, "WARN", "SKILL_NAME_DIR_MISMATCH", f"Skill name '{name_str}' differs from directory '{abs_parent}'.", 1, fl)

    if "description" not in unv:
        dr = fm.get("description")
        if isinstance(dr, (list, dict)):
            add_finding(findings, "FAIL", "NON_STRING_FIELD", "Frontmatter 'description' must be a string scalar.", 1, fl)
        elif not str(dr or "").strip():
            add_finding(findings, "FAIL", "MISSING_SKILL_DESCRIPTION", "Frontmatter missing non-empty 'description'.", 1, fl)
        else:
            ds = str(dr).strip()
            desc_chars = len(ds)
            _, _, desc_est = count_text_metrics(ds)
            if desc_est > 160:
                add_finding(findings, "WARN", "DESCRIPTION_TOO_LONG", f"Description ~{desc_est} est_tokens (>160); keep L1 metadata concise.", 1, fl)
            if not NEGATIVE_CLAUSE_RE.search(ds):
                add_finding(findings, "WARN", "MISSING_NEGATIVE_TRIGGER", "Description lacks explicit negative exclusions (when NOT to use).", 1, fl)
            if not POSITIVE_ROUTE_RE.search(NEGATIVE_CLAUSE_RE.sub(" ", ds)):
                add_finding(findings, "WARN", "MISSING_POSITIVE_TRIGGER", "Description lacks clear positive trigger outside negative clauses.", 1, fl)

    if body_ne > 250 or body_est > 5000:
        add_finding(findings, "WARN", "SKILL_BODY_VOLUME", f"SKILL.md body heavy ({body_ne} non-empty lines, ~{body_est} est_tokens).", file=fl)

    # Companion agents/openai.yaml check with strict package-boundary symlink containment!
    if pkg_check and lp.name == "SKILL.md" and lp.parent.is_dir():
        oyl = "agents/openai.yaml"
        base_resolved = lp.parent.resolve()
        agents_dir = base_resolved / "agents"
        oy_path = agents_dir / "openai.yaml"
        if agents_dir.is_symlink() or oy_path.is_symlink() or oy_path.exists():
            st, resolved_oy = check_contained_path(base_resolved, base_resolved, ("agents", "openai.yaml"))
            if st in ("escaped", "error"):
                add_finding(findings, "WARN", "LINK_UNVERIFIED", "Companion agents/openai.yaml escapes package directory or hit symlink error; skipped.", file=oyl)
            elif st == "missing":
                if oy_path.is_symlink():
                    add_finding(findings, "FAIL", "INVALID_OPENAI_YAML", "Companion agents/openai.yaml is a broken symlink.", file=oyl)
            elif resolved_oy is not None and resolved_oy.is_file():
                try:
                    oyt = resolved_oy.read_bytes().decode("utf-8").lstrip("\ufeff")
                except (OSError, UnicodeDecodeError) as exc:
                    add_finding(findings, "FAIL", "INVALID_OPENAI_YAML", f"Failed to read UTF-8 agents/openai.yaml: {exc}", file=oyl)
                else:
                    oyd, oyu = parse_yaml_lines(oyt.splitlines(), 1, oyl, findings, fail_code="INVALID_OPENAI_YAML")
                    if oyd is not None and "interface" not in oyu:
                        iface = oyd.get("interface")
                        if not isinstance(iface, dict):
                            add_finding(findings, "FAIL", "INVALID_OPENAI_YAML", "agents/openai.yaml must define an 'interface' mapping.", 1, oyl)
                        elif name_str:
                            dp = str(iface.get("default_prompt", ""))
                            slugs = re.findall(r"(?<![A-Za-z0-9_])\$([a-z][a-z0-9-]{0,63})(?![A-Za-z0-9_-])", dp)
                            if slugs and name_str not in slugs:
                                add_finding(findings, "WARN", "OPENAI_YAML_NAME_DRIFT", f"default_prompt references '${slugs[0]}' instead of '${name_str}'.", file=oyl)
                            dn = str(iface.get("display_name", ""))
                            if dn and len(dn) <= 64 and KEBAB_NAME_RE.fullmatch(dn) and dn != name_str:
                                add_finding(findings, "WARN", "OPENAI_YAML_NAME_DRIFT", f"display_name '{dn}' differs from '{name_str}'.", file=oyl)
    return desc_chars, desc_est


def build_report(file_label: str, file_type: str, metrics: Dict[str, Any], findings: List[Finding]) -> Dict[str, Any]:
    findings.sort(key=lambda f: (f.file or "", f.line is None, f.line or 0, f.code))
    fails = sum(1 for f in findings if f.severity == "FAIL")
    warns = sum(1 for f in findings if f.severity == "WARN")
    return {
        "schema_version": SCHEMA_VERSION,
        "file": file_label,
        "type": file_type,
        "metrics": metrics,
        "delta": None,
        "summary": {"status": "FAIL" if fails else ("WARN" if warns else "PASS"), "fail_count": fails, "warn_count": warns},
        "findings": [asdict(f) for f in findings],
    }


def audit_bytes(file_type: str, logical_path: Path, raw_bytes: bytes, package_check: bool = True) -> Dict[str, Any]:
    fl, utf8_bytes = str(logical_path), len(raw_bytes)
    text = raw_bytes.decode("utf-8")
    findings: List[Finding] = []
    if text.startswith("\ufeff"):
        add_finding(findings, "WARN", "UTF8_BOM", "File starts with UTF-8 BOM; remove BOM for strict parsers.", 1, fl)
        text = text[1:]

    lines = text.splitlines()
    cjk_all, ascii_all, est_all = count_text_metrics(text)
    if not text.strip():
        add_finding(findings, "FAIL", "EMPTY_FILE", "Instruction file is empty.", file=fl)
        return build_report(
            fl,
            file_type,
            {
                "total_lines": len(lines), "non_empty_lines": 0, "body_non_empty_lines": 0, "chars": len(text),
                "cjk_chars": cjk_all, "ascii_words": ascii_all, "est_tokens": est_all,
                "description_chars": None, "description_est_tokens": None, "body_chars": 0, "body_est_tokens": 0,
                "max_sentence_est_tokens": 0, "utf8_bytes": utf8_bytes,
            },
            findings,
        )

    fm, unv, body_start, has_fm = extract_frontmatter(file_type, lines, fl, findings)
    body_text = "\n".join(lines[body_start:])
    body_ne = sum(1 for ln in lines[body_start:] if ln.strip())
    _, _, body_est = count_text_metrics(body_text)

    prose, fences = split_markdown_body(lines, body_start, fl, findings)
    masked = mask_inline_code_paragraphs(prose)
    heuristic = mask_bad_table_cells(masked)

    check_links(file_type, logical_path, masked, fl, findings)
    check_common_heuristics(heuristic, fl, findings)
    max_sent = check_overlong_sentences(masked, fl, findings)

    desc_chars: Optional[int] = None
    desc_est: Optional[int] = None
    if file_type == "soul":
        check_soul(has_fm, body_ne, body_est, heuristic, fl, findings)
    elif file_type == "agents":
        check_agents(has_fm, body_ne, body_est, prose, fences, fl, findings)
    elif file_type == "skill":
        desc_chars, desc_est = check_skill(logical_path, fm, unv, has_fm, body_ne, body_est, package_check, fl, findings)

    return build_report(
        fl,
        file_type,
        {
            "total_lines": len(lines), "non_empty_lines": sum(1 for ln in lines if ln.strip()),
            "body_non_empty_lines": body_ne, "chars": len(text), "cjk_chars": cjk_all, "ascii_words": ascii_all,
            "est_tokens": est_all, "description_chars": desc_chars, "description_est_tokens": desc_est,
            "body_chars": len(body_text), "body_est_tokens": body_est, "max_sentence_est_tokens": max_sent,
            "utf8_bytes": utf8_bytes,
        },
        findings,
    )


def compute_delta(before_file: str, bm: Dict[str, Any], am: Dict[str, Any]) -> Dict[str, Any]:
    diff_opt = lambda k: None if (bm.get(k) is None or am.get(k) is None) else int(am[k]) - int(bm[k])
    return {
        "before_file": before_file,
        "non_empty_lines": int(am["non_empty_lines"]) - int(bm["non_empty_lines"]),
        "body_non_empty_lines": int(am["body_non_empty_lines"]) - int(bm["body_non_empty_lines"]),
        "chars": int(am["chars"]) - int(bm["chars"]),
        "est_tokens": int(am["est_tokens"]) - int(bm["est_tokens"]),
        "body_est_tokens": int(am["body_est_tokens"]) - int(bm["body_est_tokens"]),
        "description_est_tokens": diff_opt("description_est_tokens"),
        "utf8_bytes": int(am["utf8_bytes"]) - int(bm["utf8_bytes"]),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = CliArgumentParser(
        description="Deterministic auditor for SOUL.md, AGENTS.md/CLAUDE.md/GEMINI.md/.claude/rules/*.md, and SKILL.md."
    )
    parser.add_argument("--type", required=True, choices=["soul", "agents", "skill"], help="Target instruction file type.")
    parser.add_argument("--before", help="Optional baseline file on disk for exact before->after volume delta.")
    parser.add_argument("--stdin", action="store_true", help="Read candidate UTF-8 bytes from stdin.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit single JSON object to stdout.")
    parser.add_argument("--strict", action="store_true", help="Exit 2 when any WARN is present.")
    parser.add_argument("--no-package-check", action="store_true", help="Skip companion agents/openai.yaml check.")
    parser.add_argument("target", help="Target instruction file path (logical path when --stdin is set).")
    args = parser.parse_args(argv)

    target_path = Path(args.target)
    err = validate_canonical_type(args.type, target_path)
    if err:
        sys.stderr.write(f"Error: {err}\n")
        return 1
    try:
        if args.stdin:
            raw_bytes = sys.stdin.buffer.read()
        else:
            if not target_path.is_file():
                sys.stderr.write(f"Error: file not found: {target_path}\n")
                return 1
            raw_bytes = target_path.read_bytes()
    except OSError as exc:
        sys.stderr.write(f"Error: failed to read input: {exc}\n")
        return 1

    try:
        report = audit_bytes(args.type, target_path, raw_bytes, package_check=not args.no_package_check)
    except UnicodeDecodeError as exc:
        sys.stderr.write(f"Error: target is not valid UTF-8: {exc}\n")
        return 1

    if args.before:
        bp = Path(args.before)
        berr = validate_canonical_type(args.type, bp)
        if berr:
            sys.stderr.write(f"Error: --before {berr}\n")
            return 1
        if not bp.is_file():
            sys.stderr.write(f"Error: --before file not found: {bp}\n")
            return 1
        try:
            br = audit_bytes(args.type, bp, bp.read_bytes(), package_check=False)
        except (OSError, UnicodeDecodeError) as exc:
            sys.stderr.write(f"Error: failed to read --before file as UTF-8: {exc}\n")
            return 1
        report["delta"] = compute_delta(str(bp), br["metrics"], report["metrics"])

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        m, s = report["metrics"], report["summary"]
        print(
            f"[{s['status']}] type={report['type']} file={report['file']} "
            f"(lines={m['total_lines']}, non_empty={m['non_empty_lines']}, "
            f"est_tokens={m['est_tokens']}, chars={m['chars']}, bytes={m['utf8_bytes']})"
        )
        if report["delta"] is not None:
            d = report["delta"]
            print(f"  Delta vs {d['before_file']}: non_empty={d['non_empty_lines']:+d}, est_tokens={d['est_tokens']:+d}, chars={d['chars']:+d}, bytes={d['utf8_bytes']:+d}")
        if not report["findings"]:
            print("  No deterministic failures or warnings.")
        for it in report["findings"]:
            loc = f" (L{it['line']})" if it["line"] else ""
            ft = f" [{it['file']}]" if it.get("file") and it["file"] != report["file"] else ""
            print(f"  - [{it['severity']}] {it['code']}{ft}{loc}: {it['message']}")

    return 2 if (report["summary"]["fail_count"] > 0 or (args.strict and report["summary"]["warn_count"] > 0)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
