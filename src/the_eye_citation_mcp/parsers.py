"""Parsers for extracting DOIs and citation claims from BibTeX, Markdown, LaTeX, and text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
INLINE_DOI_RE = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[^\s\"'<>`\]\}]+)",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
BIB_ENTRY_HEADER_RE = re.compile(r"@([a-zA-Z]+)\s*\{\s*([^,\s]+)\s*,")
LATEX_CMD_RE = re.compile(r"\\[a-zA-Z]+\s*")


@dataclass
class CitationClaim:
    """A single DOI occurrence with optional bibliographic metadata for mismatch checks."""

    doi: str
    line_number: Optional[int] = None
    citation_key: str = ""
    claimed_author: str = ""
    claimed_year: Optional[int] = None
    claimed_title: str = ""


def _trim_unbalanced_closing_parens(value: str) -> str:
    """Keep balanced parentheses inside DOIs such as Lancet S0140-6736(20)30183-5."""
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    return value


def normalize_doi(raw: str) -> str:
    """Normalize a raw DOI string or doi.org URL into canonical prefix/suffix form."""
    cleaned = raw.strip()
    cleaned = DOI_PREFIX_RE.sub("", cleaned)
    cleaned = cleaned.strip().rstrip(".,;:")
    cleaned = _trim_unbalanced_closing_parens(cleaned)
    cleaned = cleaned.rstrip(".,;:\\")
    return cleaned.strip()


def fold_ascii(text: str) -> str:
    """Strip diacritics and normalize a string to lowercase ASCII tokens."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    return ascii_only.lower()


def _clean_latex(value: str) -> str:
    cleaned = value.replace("{", "").replace("}", "")
    cleaned = LATEX_CMD_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def extract_author_surnames(author_field: str) -> list[str]:
    """Extract normalized author surnames from BibTeX or plain-text author strings."""
    if not author_field or not author_field.strip():
        return []

    cleaned = _clean_latex(author_field)
    cleaned = re.sub(r"\bet\s+al\.?", "", cleaned, flags=re.IGNORECASE)
    parts = re.split(r"\s+and\s+|;", cleaned, flags=re.IGNORECASE)

    surnames: list[str] = []
    for part in parts:
        token = part.strip().strip(",")
        if not token or token.lower() in {"others", "anonymous"}:
            continue
        if "," in token:
            surname_raw = token.split(",", 1)[0].strip()
        else:
            words = [w for w in re.split(r"\s+", token) if w]
            surname_raw = words[-1] if words else ""

        folded = re.sub(r"[^a-z0-9\-]", "", fold_ascii(surname_raw))
        if folded and len(folded) >= 2 and folded not in surnames:
            surnames.append(folded)

    return surnames


def _parse_bibtex_fields(body: str) -> dict[str, str]:
    """Parse key = {value}, key = \"value\", or key = 2020 pairs from a BibTeX body."""
    fields: dict[str, str] = {}
    idx = 0
    length = len(body)

    while idx < length:
        while idx < length and body[idx] in " \t\r\n,":
            idx += 1
        if idx >= length:
            break

        key_start = idx
        while idx < length and (body[idx].isalnum() or body[idx] in "_-"):
            idx += 1
        key = body[key_start:idx].strip().lower()
        if not key:
            idx += 1
            continue

        while idx < length and body[idx] in " \t\r\n":
            idx += 1
        if idx >= length or body[idx] != "=":
            while idx < length and body[idx] != ",":
                idx += 1
            continue
        idx += 1

        while idx < length and body[idx] in " \t\r\n":
            idx += 1
        if idx >= length:
            break

        if body[idx] == "{":
            depth = 1
            idx += 1
            val_start = idx
            while idx < length and depth > 0:
                if body[idx] == "{":
                    depth += 1
                elif body[idx] == "}":
                    depth -= 1
                idx += 1
            raw_val = body[val_start : idx - 1]
        elif body[idx] == '"':
            idx += 1
            val_start = idx
            while idx < length:
                if body[idx] == '"' and (idx == val_start or body[idx - 1] != "\\"):
                    break
                idx += 1
            raw_val = body[val_start:idx]
            if idx < length and body[idx] == '"':
                idx += 1
        else:
            val_start = idx
            while idx < length and body[idx] not in ",\r\n}":
                idx += 1
            raw_val = body[val_start:idx]

        fields[key] = re.sub(r"\s+", " ", raw_val.strip())

    return fields


def _parse_bibtex_with_spans(text: str) -> tuple[list[CitationClaim], list[tuple[int, int]]]:
    """Extract BibTeX CitationClaim entries and return their character spans."""
    claims: list[CitationClaim] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    length = len(text)

    while pos < length:
        match = BIB_ENTRY_HEADER_RE.search(text, pos)
        if not match:
            break

        entry_type = match.group(1).lower()
        citation_key = match.group(2).strip()
        start_line = text.count("\n", 0, match.start()) + 1

        open_brace = text.find("{", match.start())
        depth = 1
        cursor = open_brace + 1
        while cursor < length and depth > 0:
            ch = text[cursor]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            cursor += 1

        spans.append((match.start(), cursor))
        entry_body = text[match.end() : cursor - 1]
        pos = cursor

        if entry_type in {"comment", "preamble", "string"}:
            continue

        fields = _parse_bibtex_fields(entry_body)
        raw_doi = fields.get("doi", "")
        if not raw_doi and "url" in fields:
            url_match = INLINE_DOI_RE.search(fields["url"])
            if url_match:
                raw_doi = url_match.group(1)

        doi = normalize_doi(raw_doi)
        if not doi:
            continue

        claimed_year: Optional[int] = None
        for year_key in ("year", "date"):
            if year_key in fields:
                ym = YEAR_RE.search(fields[year_key])
                if ym:
                    claimed_year = int(ym.group(1))
                    break

        claimed_author = _clean_latex(fields.get("author", ""))
        claimed_title = _clean_latex(fields.get("title", ""))

        claims.append(
            CitationClaim(
                doi=doi,
                line_number=start_line,
                citation_key=citation_key,
                claimed_author=claimed_author,
                claimed_year=claimed_year,
                claimed_title=claimed_title,
            )
        )

    return claims, spans


def parse_bibtex(text: str) -> list[CitationClaim]:
    """Extract CitationClaim entries from a BibTeX string."""
    claims, _ = _parse_bibtex_with_spans(text)
    return claims


def extract_inline_dois(text: str) -> list[CitationClaim]:
    """Extract inline DOIs from Markdown, LaTeX, or plain text with line numbers."""
    claims: list[CitationClaim] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        seen_on_line: set[str] = set()
        for match in INLINE_DOI_RE.finditer(line):
            doi = normalize_doi(match.group(1))
            if doi and doi.lower() not in seen_on_line:
                seen_on_line.add(doi.lower())
                claims.append(CitationClaim(doi=doi, line_number=line_no))
    return claims


def _mask_spans_preserving_newlines(text: str, spans: list[tuple[int, int]]) -> str:
    """Replace character spans with spaces while preserving line numbers."""
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for idx in range(start, min(end, len(chars))):
            if chars[idx] != "\n":
                chars[idx] = " "
    return "".join(chars)


def extract_claims_from_text(text: str, fmt: str = "auto") -> list[CitationClaim]:
    """Extract DOI claims from Markdown, BibTeX, LaTeX, or plain text."""
    mode = (fmt or "auto").strip().lower()
    if mode == "bibtex":
        return parse_bibtex(text)
    if mode in {"markdown", "latex", "text"}:
        return extract_inline_dois(text)

    bib_claims, spans = _parse_bibtex_with_spans(text)
    masked = _mask_spans_preserving_newlines(text, spans)
    inline_claims = extract_inline_dois(masked)

    combined = bib_claims + inline_claims
    combined.sort(key=lambda c: (c.line_number or 0, c.doi.lower()))
    return combined
