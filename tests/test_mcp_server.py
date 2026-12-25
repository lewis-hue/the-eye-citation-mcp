"""Unit and stdio JSON-RPC 2.0 integration tests for the-eye-citation-mcp."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from the_eye_citation_mcp.formatter import format_apa7, format_bibtex, format_citations, format_ieee
from the_eye_citation_mcp.parsers import extract_claims_from_text, normalize_doi
from the_eye_citation_mcp.server import CitationMcpServer, serve_stdio
from the_eye_citation_mcp.verifier import verify_doi

SAMPLE_DOI = "10.1038/nature12373"
RETRACTED_DOI = "10.1016/S0140-6736(20)31180-6"
FAKE_DOI = "10.9999/definitely.not.a.real.doi.2026"


def _fake_fetcher(url: str, user_agent: str, timeout: float):
    if "10.1038%2Fnature12373" in url:
        if "api.crossref.org" in url:
            return (
                {
                    "message": {
                        "title": ["Nanometre-scale thermometry in a living cell"],
                        "published-print": {"date-parts": [[2013, 8, 1]]},
                        "container-title": ["Nature"],
                        "volume": "500",
                        "issue": "7460",
                        "page": "54-58",
                        "publisher": "Springer Science and Business Media LLC",
                        "type": "journal-article",
                        "author": [
                            {"given": "G.", "family": "Kucsko"},
                            {"given": "P. C.", "family": "Maurer"},
                            {"given": "N. Y.", "family": "Yao"},
                        ],
                        "is-referenced-by-count": 2100,
                    }
                },
                None,
            )
        if "api.openalex.org" in url:
            return (
                {
                    "id": "https://openalex.org/W2123456789",
                    "title": "Nanometre-scale thermometry in a living cell",
                    "publication_year": 2013,
                    "cited_by_count": 2450,
                    "is_retracted": False,
                    "open_access": {"is_oa": True, "oa_url": "https://arxiv.org/abs/1304.1068"},
                },
                None,
            )

    if "10.1016%2FS0140-6736%2820%2931180-6" in url:
        if "api.crossref.org" in url:
            return (
                {
                    "message": {
                        "title": ["RETRACTED: Hydroxychloroquine or chloroquine for COVID-19"],
                        "published-online": {"date-parts": [[2020, 5, 22]]},
                        "container-title": ["The Lancet"],
                        "type": "journal-article",
                        "author": [{"given": "Mandeep R.", "family": "Mehra"}],
                        "relation": {"is-retracted-by": [{"id": "10.1016/S0140-6736(20)31324-6"}]},
                    }
                },
                None,
            )
        if "api.openalex.org" in url:
            return (
                {
                    "id": "https://openalex.org/W3026890000",
                    "title": "RETRACTED: Hydroxychloroquine or chloroquine for COVID-19",
                    "publication_year": 2020,
                    "is_retracted": True,
                },
                None,
            )

    return None, None


def test_normalize_doi_handles_urls_punctuation_and_balanced_parens():
    assert normalize_doi("https://doi.org/10.1038/nature12373.") == "10.1038/nature12373"
    assert normalize_doi("doi: 10.1016/S0140-6736(20)31180-6)") == "10.1016/S0140-6736(20)31180-6"
    assert normalize_doi("http://dx.doi.org/10.1145/3292500.3330701,") == "10.1145/3292500.3330701"


def test_extract_claims_mixed_markdown_bibtex_and_latex():
    draft = r"""
# Literature Review

See Kucsko et al. (https://doi.org/10.1038/nature12373) and \doi{10.9999/definitely.not.a.real.doi.2026}.

```bibtex
@article{mehra2020,
  author = {Mehra, Mandeep R.},
  title = {Hydroxychloroquine study},
  year = {2020},
  doi = {10.1016/S0140-6736(20)31180-6}
}
```
"""
    claims = extract_claims_from_text(draft, fmt="auto")
    dois = [c.doi for c in claims]
    assert SAMPLE_DOI in dois
    assert FAKE_DOI in dois
    assert RETRACTED_DOI in dois
    bib_claim = [c for c in claims if c.doi == RETRACTED_DOI][0]
    assert bib_claim.citation_key == "mehra2020"
    assert bib_claim.claimed_author == "Mehra, Mandeep R."
    assert bib_claim.claimed_year == 2020


def test_verify_doi_statuses_and_mismatches():
    ok = verify_doi(SAMPLE_DOI, claimed_author="Kucsko", claimed_year=2013, fetcher=_fake_fetcher)
    assert ok.status == "VERIFIED"
    assert ok.verified is True
    assert ok.is_retracted is False
    assert ok.cited_by_count == 2450

    retracted = verify_doi(RETRACTED_DOI, fetcher=_fake_fetcher)
    assert retracted.status == "RETRACTED"
    assert retracted.is_retracted is True
    assert "Crossref" in retracted.retraction_source
    assert "OpenAlex" in retracted.retraction_source

    missing = verify_doi(FAKE_DOI, fetcher=_fake_fetcher)
    assert missing.status == "NOT_FOUND"
    assert missing.verified is False

    mismatch = verify_doi(SAMPLE_DOI, claimed_author="Einstein", claimed_year=2025, fetcher=_fake_fetcher)
    assert mismatch.status == "MISMATCH"
    assert mismatch.author_mismatch is True
    assert mismatch.year_mismatch is True

    tol = verify_doi(SAMPLE_DOI, claimed_author="Kucsko", claimed_year=2014, year_tolerance=1, fetcher=_fake_fetcher)
    assert tol.status == "VERIFIED"


def test_formatters_apa7_ieee_bibtex_and_no_unicode_dashes():
    res = verify_doi(SAMPLE_DOI, fetcher=_fake_fetcher)
    apa = format_apa7(res)
    ieee = format_ieee(res)
    bib = format_bibtex(res)

    assert "Kucsko, G., Maurer, P. C., & Yao, N. Y. (2013)." in apa
    assert "Nature, 500(7460), 54-58." in apa
    assert "https://doi.org/10.1038/nature12373" in apa

    assert 'G. Kucsko, P. C. Maurer, and N. Y. Yao, "Nanometre-scale thermometry in a living cell,"' in ieee
    assert "vol. 500, no. 7460, pp. 54-58, 2013, doi: 10.1038/nature12373." in ieee

    assert "@article{kucsko2013nanometre," in bib
    assert "pages = {54--58}," in bib
    assert "doi = {10.1038/nature12373}," in bib

    for text in (apa, ieee, bib):
        assert "\u2014" not in text
        assert "\u2013" not in text

    custom = format_citations(res, styles=["bibtex"], citation_key="customKey2013")
    assert "@article{customKey2013," in custom["bibtex"]


def test_mcp_server_jsonrpc_protocol_and_all_tools():
    server = CitationMcpServer(delay=0.0, fetcher=_fake_fetcher)

    # initialize
    init_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest", "version": "1.0"}},
        }
    )
    assert init_resp is not None
    assert init_resp["id"] == 1
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["serverInfo"]["name"] == "the-eye-citation-mcp"

    # notification produces no response
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    # ping
    ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    # tools/list
    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_resp is not None
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == ["verify_doi", "audit_citations_text", "format_citation_from_doi"]

    # tools/call: verify_doi
    call_verify = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "verify_doi", "arguments": {"doi": SAMPLE_DOI, "claimed_year": 2013}},
        }
    )
    verify_payload = json.loads(call_verify["result"]["content"][0]["text"])
    assert call_verify["result"]["isError"] is False
    assert verify_payload["status"] == "VERIFIED"

    # tools/call: audit_citations_text
    draft = f"Valid: {SAMPLE_DOI}\nRetracted: {RETRACTED_DOI}\nFake: {FAKE_DOI}\n"
    call_audit = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "audit_citations_text", "arguments": {"text": draft}},
        }
    )
    audit_payload = json.loads(call_audit["result"]["content"][0]["text"])
    assert audit_payload["summary"]["total_claims"] == 3
    assert audit_payload["summary"]["verified"] == 1
    assert audit_payload["summary"]["retracted"] == 1
    assert audit_payload["summary"]["not_found"] == 1
    assert audit_payload["summary"]["all_clean"] is False
    assert len(audit_payload["flagged"]) == 2

    # tools/call: format_citation_from_doi
    call_fmt = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "format_citation_from_doi", "arguments": {"doi": SAMPLE_DOI}},
        }
    )
    fmt_payload = json.loads(call_fmt["result"]["content"][0]["text"])
    assert fmt_payload["verified"] is True
    assert set(fmt_payload["citations"].keys()) == {"apa7", "ieee", "bibtex"}

    # error handling
    unknown_method = server.handle_message({"jsonrpc": "2.0", "id": 7, "method": "nope/method"})
    assert unknown_method["error"]["code"] == -32601

    unknown_tool = server.handle_message(
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "does_not_exist", "arguments": {}}}
    )
    assert unknown_tool["error"]["code"] == -32602


def test_stdio_transport_both_jsonl_and_content_length_framing():
    server = CitationMcpServer(delay=0.0, fetcher=_fake_fetcher)

    # Newline-delimited JSON
    req1 = json.dumps({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
    notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    req2 = json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
    stdin_buf = io.BytesIO(f"{req1}\n{notif}\n{req2}\n".encode("utf-8"))
    stdout_buf = io.BytesIO()

    assert serve_stdio(server, stdin=stdin_buf, stdout=stdout_buf) == 0
    lines = [ln for ln in stdout_buf.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2
    assert json.loads(lines[0])["id"] == 10
    assert json.loads(lines[1])["id"] == 11

    # Content-Length framing
    lsp_body = json.dumps({"jsonrpc": "2.0", "id": 20, "method": "ping"}).encode("utf-8")
    lsp_in = io.BytesIO(f"Content-Length: {len(lsp_body)}\r\n\r\n".encode("ascii") + lsp_body)
    lsp_out = io.BytesIO()
    assert serve_stdio(server, stdin=lsp_in, stdout=lsp_out) == 0
    raw_out = lsp_out.getvalue()
    assert raw_out.startswith(b"Content-Length:")
    _, body = raw_out.split(b"\r\n\r\n", 1)
    assert json.loads(body.decode("utf-8")) == {"jsonrpc": "2.0", "id": 20, "result": {}}


def test_subprocess_stdio_initialize_tools_list_and_live_verify():
    """Spawn the real MCP server via `python -m the_eye_citation_mcp` over stdio."""
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )

    messages = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "stdio-test", "version": "0.1"}},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "verify_doi", "arguments": {"doi": SAMPLE_DOI, "claimed_year": 2013}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "format_citation_from_doi", "arguments": {"doi": SAMPLE_DOI}},
        },
    ]
    payload = "\n".join(json.dumps(m) for m in messages) + "\n"

    proc = subprocess.run(
        [sys.executable, "-m", "the_eye_citation_mcp", "--timeout", "15"],
        input=payload.encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=45,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr.decode('utf-8', errors='replace')}"
    out_lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert len(out_lines) == 4

    resp_init, resp_list, resp_verify, resp_fmt = [json.loads(ln) for ln in out_lines]
    assert resp_init["result"]["serverInfo"]["name"] == "the-eye-citation-mcp"
    assert len(resp_list["result"]["tools"]) == 3

    live_verify = json.loads(resp_verify["result"]["content"][0]["text"])
    assert live_verify["status"] == "VERIFIED"
    assert live_verify["year"] == 2013
    assert "thermometry" in live_verify["title"].lower()

    live_fmt = json.loads(resp_fmt["result"]["content"][0]["text"])
    assert live_fmt["verified"] is True
    assert "https://doi.org/10.1038/nature12373" in live_fmt["citations"]["apa7"]
    assert "doi: 10.1038/nature12373." in live_fmt["citations"]["ieee"]
    assert "@article{" in live_fmt["citations"]["bibtex"]
