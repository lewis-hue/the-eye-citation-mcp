"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, BinaryIO, Optional

from . import __version__
from .formatter import format_citations
from .parsers import extract_claims_from_text
from .verifier import (
    JsonFetcher,
    build_user_agent,
    fetch_json,
    verify_claims,
    verify_doi,
)

SERVER_NAME = "the-eye-citation-mcp"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
VALID_FORMATS = {"auto", "markdown", "bibtex", "latex", "text"}
VALID_STYLES = {"apa7", "ieee", "bibtex"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "verify_doi",
        "description": (
            "Verify a single DOI live against Crossref and OpenAlex, check retraction status, "
            "and optionally detect claimed author or publication year mismatches."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "doi": {
                    "type": "string",
                    "description": "DOI string or doi.org URL (for example '10.1038/nature12373').",
                },
                "claimed_author": {
                    "type": "string",
                    "description": "Optional author name or surname claimed in the manuscript.",
                },
                "claimed_year": {
                    "type": "integer",
                    "description": "Optional publication year claimed in the manuscript.",
                },
                "year_tolerance": {
                    "type": "integer",
                    "description": "Allowed year difference for online-first vs print dates (default 0).",
                    "default": 0,
                    "minimum": 0,
                    "maximum": 5,
                },
            },
            "required": ["doi"],
            "additionalProperties": False,
        },
    },
    {
        "name": "audit_citations_text",
        "description": (
            "Extract all DOIs from a Markdown, BibTeX, LaTeX, or plain-text draft and batch-verify "
            "them against Crossref and OpenAlex, flagging fabricated, missing, retracted, or mismatched citations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Manuscript draft or bibliography content containing DOIs or BibTeX entries.",
                },
                "format": {
                    "type": "string",
                    "enum": ["auto", "markdown", "bibtex", "latex", "text"],
                    "description": "Input parser mode (default 'auto' parses both BibTeX entries and inline DOIs).",
                    "default": "auto",
                },
                "year_tolerance": {
                    "type": "integer",
                    "description": "Allowed year difference for BibTeX metadata mismatch checks (default 0).",
                    "default": 0,
                    "minimum": 0,
                    "maximum": 5,
                },
                "max_dois": {
                    "type": "integer",
                    "description": "Maximum unique DOIs to verify in one call (default 50, max 100).",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 100,
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "format_citation_from_doi",
        "description": (
            "Resolve a DOI live via Crossref and OpenAlex and return clean APA 7th, IEEE, "
            "and BibTeX formatted citations along with retraction status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "doi": {
                    "type": "string",
                    "description": "DOI string or doi.org URL to resolve and format.",
                },
                "styles": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["apa7", "ieee", "bibtex"],
                    },
                    "description": "Citation styles to include (default ['apa7', 'ieee', 'bibtex']).",
                },
                "citation_key": {
                    "type": "string",
                    "description": "Optional custom BibTeX citation key (auto-generated if omitted).",
                },
            },
            "required": ["doi"],
            "additionalProperties": False,
        },
    },
]


class CitationMcpServer:
    """Stateless JSON-RPC 2.0 handler implementing the MCP stdio tool server."""

    def __init__(
        self,
        *,
        mailto: str = "",
        timeout: float = 15.0,
        delay: float = 0.1,
        fetcher: JsonFetcher = fetch_json,
    ) -> None:
        self.user_agent = build_user_agent(version=__version__, mailto=mailto)
        self.timeout = timeout
        self.delay = delay
        self.fetcher = fetcher

    def _ok(self, req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _err(self, req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def _tool_result(self, payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "isError": is_error,
        }

    def _handle_verify_doi(self, args: dict[str, Any]) -> dict[str, Any]:
        doi = args.get("doi")
        if not isinstance(doi, str) or not doi.strip():
            return self._tool_result({"error": "Argument 'doi' must be a non-empty string."}, is_error=True)

        claimed_author = args.get("claimed_author", "")
        if claimed_author is None:
            claimed_author = ""
        if not isinstance(claimed_author, str):
            return self._tool_result({"error": "Argument 'claimed_author' must be a string."}, is_error=True)

        claimed_year = args.get("claimed_year")
        if claimed_year is not None and (isinstance(claimed_year, bool) or not isinstance(claimed_year, int)):
            return self._tool_result({"error": "Argument 'claimed_year' must be an integer."}, is_error=True)

        year_tolerance = args.get("year_tolerance", 0)
        if isinstance(year_tolerance, bool) or not isinstance(year_tolerance, int) or year_tolerance < 0:
            return self._tool_result(
                {"error": "Argument 'year_tolerance' must be a non-negative integer."},
                is_error=True,
            )

        res = verify_doi(
            doi,
            user_agent=self.user_agent,
            timeout=self.timeout,
            claimed_author=claimed_author,
            claimed_year=claimed_year,
            year_tolerance=year_tolerance,
            fetcher=self.fetcher,
        )
        return self._tool_result(res.to_public_dict())

    def _handle_audit_citations_text(self, args: dict[str, Any]) -> dict[str, Any]:
        text = args.get("text")
        if not isinstance(text, str):
            return self._tool_result({"error": "Argument 'text' must be a string."}, is_error=True)

        fmt = args.get("format", "auto")
        if not isinstance(fmt, str) or fmt.strip().lower() not in VALID_FORMATS:
            return self._tool_result(
                {"error": f"Argument 'format' must be one of {sorted(VALID_FORMATS)}."},
                is_error=True,
            )

        year_tolerance = args.get("year_tolerance", 0)
        if isinstance(year_tolerance, bool) or not isinstance(year_tolerance, int) or year_tolerance < 0:
            return self._tool_result(
                {"error": "Argument 'year_tolerance' must be a non-negative integer."},
                is_error=True,
            )

        max_dois = args.get("max_dois", 50)
        if isinstance(max_dois, bool) or not isinstance(max_dois, int) or not (1 <= max_dois <= 100):
            return self._tool_result(
                {"error": "Argument 'max_dois' must be an integer between 1 and 100."},
                is_error=True,
            )

        claims = extract_claims_from_text(text, fmt=fmt)
        results, truncated = verify_claims(
            claims,
            user_agent=self.user_agent,
            timeout=self.timeout,
            delay=self.delay,
            year_tolerance=year_tolerance,
            max_unique_dois=max_dois,
            fetcher=self.fetcher,
        )

        verified_count = sum(1 for r in results if r.status == "VERIFIED")
        not_found_count = sum(1 for r in results if r.status == "NOT_FOUND")
        retracted_count = sum(1 for r in results if r.status == "RETRACTED")
        mismatch_count = sum(1 for r in results if r.status == "MISMATCH")
        unique_dois = len({r.doi.lower() for r in results})

        public_results = [r.to_public_dict() for r in results]
        flagged = [item for item in public_results if item["status"] != "VERIFIED"]

        payload = {
            "summary": {
                "total_claims": len(results),
                "unique_dois": unique_dois,
                "verified": verified_count,
                "not_found": not_found_count,
                "retracted": retracted_count,
                "mismatch": mismatch_count,
                "all_clean": len(flagged) == 0,
                "truncated": truncated,
            },
            "flagged": flagged,
            "results": public_results,
        }
        return self._tool_result(payload)

    def _handle_format_citation_from_doi(self, args: dict[str, Any]) -> dict[str, Any]:
        doi = args.get("doi")
        if not isinstance(doi, str) or not doi.strip():
            return self._tool_result({"error": "Argument 'doi' must be a non-empty string."}, is_error=True)

        styles = args.get("styles", ["apa7", "ieee", "bibtex"])
        if not isinstance(styles, list) or not styles or any(
            not isinstance(s, str) or s.strip().lower() not in VALID_STYLES for s in styles
        ):
            return self._tool_result(
                {"error": f"Argument 'styles' must be a non-empty list of {sorted(VALID_STYLES)}."},
                is_error=True,
            )

        citation_key = args.get("citation_key", "")
        if citation_key is None:
            citation_key = ""
        if not isinstance(citation_key, str):
            return self._tool_result({"error": "Argument 'citation_key' must be a string."}, is_error=True)

        res = verify_doi(
            doi,
            user_agent=self.user_agent,
            timeout=self.timeout,
            fetcher=self.fetcher,
        )
        if not res.verified:
            return self._tool_result(
                {
                    "doi": res.doi,
                    "verified": False,
                    "status": res.status,
                    "error": res.error or "DOI not found in Crossref or OpenAlex.",
                    "citations": {},
                },
                is_error=True,
            )

        formatted = format_citations(res, styles=styles, citation_key=citation_key)
        payload = {
            "doi": res.doi,
            "doi_url": f"https://doi.org/{res.doi}",
            "verified": True,
            "status": res.status,
            "is_retracted": res.is_retracted,
            "retraction_source": res.retraction_source,
            "citations": formatted,
            "metadata": {
                "title": res.title,
                "year": res.year,
                "venue": res.venue,
                "volume": res.volume,
                "issue": res.issue,
                "pages": res.pages,
                "authors": res.authors,
                "work_type": res.work_type,
            },
        }
        return self._tool_result(payload)

    def handle_message(self, message: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process one JSON-RPC 2.0 request or notification and return an optional response."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._err(None, -32600, "Invalid JSON-RPC 2.0 request.")

        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")
        params = message.get("params") or {}

        if not isinstance(method, str):
            return self._err(req_id, -32600, "Missing or invalid 'method'.") if has_id else None

        # Notifications (no id) must never produce a JSON-RPC response.
        if not has_id:
            return None

        if method == "initialize":
            requested_version = params.get("protocolVersion") if isinstance(params, dict) else None
            negotiated = (
                requested_version
                if isinstance(requested_version, str) and requested_version in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return self._ok(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {
                            "listChanged": False,
                        }
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": __version__,
                    },
                },
            )

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            return self._ok(req_id, {"tools": TOOLS})

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._err(req_id, -32602, "Invalid params for tools/call.")
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return self._err(req_id, -32602, "Tool 'arguments' must be an object.")

            if tool_name == "verify_doi":
                return self._ok(req_id, self._handle_verify_doi(arguments))
            if tool_name == "audit_citations_text":
                return self._ok(req_id, self._handle_audit_citations_text(arguments))
            if tool_name == "format_citation_from_doi":
                return self._ok(req_id, self._handle_format_citation_from_doi(arguments))
            return self._err(req_id, -32602, f"Unknown tool: {tool_name}")

        return self._err(req_id, -32601, f"Method not found: {method}")


def _read_message(stream: BinaryIO) -> tuple[Optional[bytes], str]:
    """Read one JSON-RPC message (supports newline-delimited JSON and Content-Length framing)."""
    while True:
        first_line = stream.readline()
        if not first_line:
            return None, "jsonl"
        stripped = first_line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith(b"content-length:"):
            headers = [stripped]
            while True:
                hdr_line = stream.readline()
                if not hdr_line or hdr_line in (b"\r\n", b"\n"):
                    break
                headers.append(hdr_line.strip())
            content_length = 0
            for hdr in headers:
                if hdr.lower().startswith(b"content-length:"):
                    _, val = hdr.split(b":", 1)
                    content_length = int(val.strip())
            if content_length <= 0:
                return None, "lsp"
            body = stream.read(content_length)
            return body, "lsp"

        return stripped, "jsonl"


def _write_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    server: CitationMcpServer,
    stdin: Optional[BinaryIO] = None,
    stdout: Optional[BinaryIO] = None,
) -> int:
    """Run the MCP JSON-RPC 2.0 loop over stdin/stdout."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer

    while True:
        raw, framing = _read_message(in_stream)
        if raw is None:
            break
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _write_message(
                out_stream,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                framing,
            )
            continue

        response = server.handle_message(msg)
        if response is not None:
            _write_message(out_stream, response, framing)

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="the-eye-citation-mcp",
        description="Zero-key MCP server for live Crossref and OpenAlex DOI verification and citation formatting.",
    )
    parser.add_argument(
        "--mailto",
        default="",
        help="Optional contact email included in User-Agent for Crossref and OpenAlex polite pools.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request HTTP timeout in seconds (default: 15.0).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.1,
        help="Delay in seconds between distinct DOI lookups in batch mode (default: 0.1).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    server = CitationMcpServer(mailto=args.mailto, timeout=args.timeout, delay=args.delay)
    return serve_stdio(server)
