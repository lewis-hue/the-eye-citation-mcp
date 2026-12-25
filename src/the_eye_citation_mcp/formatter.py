"""Citation style formatters (APA 7th, IEEE, and BibTeX) from resolved DOI metadata."""

from __future__ import annotations

import re
from typing import Iterable

from .parsers import fold_ascii
from .verifier import AuthorRecord, DoiVerificationResult

STOP_WORDS = {
    "a",
    "an",
    "the",
    "of",
    "in",
    "on",
    "for",
    "to",
    "and",
    "with",
    "by",
    "from",
    "at",
    "as",
}

CROSSREF_TO_BIBTEX_TYPE = {
    "journal-article": "article",
    "article": "article",
    "proceedings-article": "inproceedings",
    "conference-paper": "inproceedings",
    "book": "book",
    "monograph": "book",
    "book-chapter": "incollection",
    "posted-content": "misc",
    "preprint": "misc",
    "dataset": "misc",
    "dissertation": "phdthesis",
}


def _initials(given: str) -> str:
    """Convert given name(s) into spaced initials (e.g., 'Jean-Luc' -> 'J.-L.')."""
    if not given.strip():
        return ""
    tokens: list[str] = []
    for part in given.strip().split():
        cleaned = part.strip(".")
        if not cleaned:
            continue
        if "-" in cleaned:
            sub = [f"{s[0].upper()}." for s in cleaned.split("-") if s]
            if sub:
                tokens.append("-".join(sub))
        else:
            tokens.append(f"{cleaned[0].upper()}.")
    return " ".join(tokens)


def _format_apa_author(rec: AuthorRecord) -> str:
    if rec.family:
        init = _initials(rec.given)
        return f"{rec.family}, {init}" if init else rec.family
    return rec.literal or rec.full_name


def _format_apa_authors(records: list[AuthorRecord]) -> str:
    formatted = [_format_apa_author(r) for r in records if r.full_name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) <= 20:
        return ", ".join(formatted[:-1]) + ", & " + formatted[-1]
    return ", ".join(formatted[:19]) + ", ... " + formatted[-1]


def _format_ieee_author(rec: AuthorRecord) -> str:
    if rec.family:
        init = _initials(rec.given)
        return f"{init} {rec.family}".strip()
    return rec.literal or rec.full_name


def _format_ieee_authors(records: list[AuthorRecord]) -> str:
    formatted = [_format_ieee_author(r) for r in records if r.full_name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) == 2:
        return f"{formatted[0]} and {formatted[1]}"
    if len(formatted) <= 6:
        return ", ".join(formatted[:-1]) + ", and " + formatted[-1]
    return f"{formatted[0]} et al."


def _clean_title(title: str) -> str:
    cleaned = re.sub(r"\s+", " ", title.strip())
    for ch in ("\u2013", "\u2014"):
        cleaned = cleaned.replace(ch, "-")
    return cleaned.rstrip(".")


def _clean_ascii_dashes(value: str) -> str:
    out = value.strip()
    for ch in ("\u2013", "\u2014", "\u2212"):
        out = out.replace(ch, "-")
    return out


def format_apa7(result: DoiVerificationResult) -> str:
    """Format a verified DOI result in APA 7th edition plain text."""
    authors = _format_apa_authors(result.author_records)
    year_str = f"({result.year})" if result.year else "(n.d.)"
    title = _clean_title(result.title) or "Untitled"
    venue = _clean_ascii_dashes(result.venue)
    volume = _clean_ascii_dashes(result.volume)
    issue = _clean_ascii_dashes(result.issue)
    pages = _clean_ascii_dashes(result.pages)
    doi_url = f"https://doi.org/{result.doi}"

    parts: list[str] = []
    if authors:
        parts.append(f"{authors} {year_str}.")
    else:
        parts.append(f"{title}. {year_str}.")

    if authors:
        parts.append(f"{title}.")

    if venue:
        venue_block = venue
        if volume and issue:
            venue_block += f", {volume}({issue})"
        elif volume:
            venue_block += f", {volume}"
        if pages:
            venue_block += f", {pages}"
        parts.append(f"{venue_block}.")
    elif result.publisher:
        parts.append(f"{_clean_ascii_dashes(result.publisher)}.")

    parts.append(doi_url)
    return " ".join(parts)


def format_ieee(result: DoiVerificationResult) -> str:
    """Format a verified DOI result in IEEE style plain text."""
    authors = _format_ieee_authors(result.author_records)
    title = _clean_title(result.title) or "Untitled"
    venue = _clean_ascii_dashes(result.venue)
    volume = _clean_ascii_dashes(result.volume)
    issue = _clean_ascii_dashes(result.issue)
    pages = _clean_ascii_dashes(result.pages)

    segments: list[str] = []
    if authors:
        segments.append(f'{authors}, "{title},"')
    else:
        segments.append(f'"{title},"')

    if venue:
        segments.append(f"{venue},")
    if volume:
        segments.append(f"vol. {volume},")
    if issue:
        segments.append(f"no. {issue},")
    if pages:
        prefix = "pp." if "-" in pages else "p."
        segments.append(f"{prefix} {pages},")
    if result.year:
        segments.append(f"{result.year},")
    segments.append(f"doi: {result.doi}.")
    return " ".join(segments)


def generate_citation_key(result: DoiVerificationResult, custom_key: str = "") -> str:
    """Generate a deterministic BibTeX citation key such as `lewis2024verifiable`."""
    if custom_key.strip():
        cleaned = re.sub(r"[^a-zA-Z0-9_:\-]", "", custom_key.strip())
        if cleaned:
            return cleaned

    surname = "ref"
    if result.author_records:
        first = result.author_records[0]
        raw_surname = first.family or first.literal or first.full_name
        folded = re.sub(r"[^a-z0-9]", "", fold_ascii(raw_surname))
        if folded:
            surname = folded

    year_part = str(result.year) if result.year else "nd"

    title_word = ""
    for token in re.findall(r"[a-zA-Z0-9]+", fold_ascii(result.title)):
        if token not in STOP_WORDS and len(token) >= 3:
            title_word = token
            break

    return f"{surname}{year_part}{title_word}"


def _escape_bibtex(value: str) -> str:
    cleaned = _clean_ascii_dashes(value)
    cleaned = cleaned.replace("{", "\\{").replace("}", "\\}")
    return cleaned


def format_bibtex(result: DoiVerificationResult, citation_key: str = "") -> str:
    """Format a verified DOI result as a clean BibTeX entry."""
    entry_type = CROSSREF_TO_BIBTEX_TYPE.get(result.work_type.lower(), "article")
    if entry_type == "article" and not result.venue:
        entry_type = "misc"

    key = generate_citation_key(result, custom_key=citation_key)

    bib_authors: list[str] = []
    for rec in result.author_records:
        if rec.family and rec.given:
            bib_authors.append(f"{rec.family}, {rec.given}")
        elif rec.family:
            bib_authors.append(rec.family)
        elif rec.literal:
            bib_authors.append(rec.literal)

    lines = [f"@{entry_type}{{{key},"]
    if bib_authors:
        lines.append(f"  author = {{{_escape_bibtex(' and '.join(bib_authors))}}},")
    if result.title:
        lines.append(f"  title = {{{{{_escape_bibtex(_clean_title(result.title))}}}}},")
    if result.venue:
        venue_field = "booktitle" if entry_type in {"inproceedings", "incollection"} else "journal"
        lines.append(f"  {venue_field} = {{{_escape_bibtex(result.venue)}}},")
    if result.year:
        lines.append(f"  year = {{{result.year}}},")
    if result.volume:
        lines.append(f"  volume = {{{_escape_bibtex(result.volume)}}},")
    if result.issue:
        lines.append(f"  number = {{{_escape_bibtex(result.issue)}}},")
    if result.pages:
        bib_pages = _clean_ascii_dashes(result.pages).replace("-", "--")
        lines.append(f"  pages = {{{bib_pages}}},")
    if result.publisher:
        lines.append(f"  publisher = {{{_escape_bibtex(result.publisher)}}},")
    lines.append(f"  doi = {{{result.doi}}},")
    lines.append(f"  url = {{https://doi.org/{result.doi}}}")
    lines.append("}")
    return "\n".join(lines)


def format_citations(
    result: DoiVerificationResult,
    styles: Iterable[str] = ("apa7", "ieee", "bibtex"),
    citation_key: str = "",
) -> dict[str, str]:
    """Return requested citation styles for a resolved DOI result."""
    output: dict[str, str] = {}
    for raw_style in styles:
        style = raw_style.strip().lower()
        if style == "apa7":
            output["apa7"] = format_apa7(result)
        elif style == "ieee":
            output["ieee"] = format_ieee(result)
        elif style == "bibtex":
            output["bibtex"] = format_bibtex(result, citation_key=citation_key)
    return output
