"""Offline checks for the fixed scrape and index; makes no Gemini requests."""

from collections import Counter
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi import HTTPException
from pydantic import ValidationError

from .api import AskRequest, AskResponse, ask
from .common import canonical_url, read_json, short_hash
from .config import CLEAN_DIR, HTML_DIR, INDEX_MANIFEST, SCRAPE_MANIFEST, URLS_FILE
from .gemini import GeminiQuotaError, GeminiServiceError, GeminiUnavailableError
from .index import collection, make_chunks
from .qa import DatabaseError, answer_question
from .scrape import clean_page


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify():
    listed = [
        canonical_url(line)
        for line in URLS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    unique = set(listed)
    check(len(listed) == 13 and len(unique) == 12, "Expected 13 URLs with one duplicate.")

    scraped = read_json(SCRAPE_MANIFEST, {})
    indexed = read_json(INDEX_MANIFEST, {})
    counts = Counter(item.get("status") for item in scraped.values())
    check(set(scraped) == unique, "Scrape manifest does not match urls.txt.")
    check(counts == {"ok": 11, "not_found": 1}, f"Unexpected scrape statuses: {counts}")
    check(set(indexed) == {url for url, item in scraped.items() if item["status"] == "ok"},
          "Index manifest does not match the successful pages.")

    all_chunks = []
    block_counts = Counter()
    for url, item in scraped.items():
        if item["status"] != "ok":
            continue
        key = short_hash(url)
        html_path = HTML_DIR / f"{key}.html"
        clean_path = CLEAN_DIR / f"{key}.json"
        check(html_path.exists() and clean_path.exists(), f"Missing cached page: {url}")
        page = read_json(clean_path, {})
        html = html_path.read_bytes()
        expected = clean_page(html, page["url"])
        check(page == expected, f"Cleaned page is stale or differs from cached HTML: {url}")
        check(page["content_hash"] == item["content_hash"], f"Scrape hash mismatch: {url}")
        check(all(block["heading"] for block in page["blocks"]), f"Missing heading: {url}")
        check(not any(block["heading"] == "Feedback" for block in page["blocks"]),
              f"Feedback clutter remains: {url}")
        block_counts.update(block["type"] for block in page["blocks"])

        soup = BeautifulSoup(html, "html.parser")
        article = soup.select_one(".td-content") or soup.select_one("article") or soup.select_one("main")
        source_code = [
            pre.get_text(separator="", strip=False)
            for pre in article.select("pre")
            if pre.find_parent(id="pre-footer") is None
        ]
        cleaned_code = [block["text"] for block in page["blocks"] if block["type"] == "code"]
        check(cleaned_code == source_code, f"Code examples changed or disappeared: {url}")

        chunks = make_chunks(page)
        check([chunk["text"] for chunk in chunks if chunk["kind"] == "code"] == cleaned_code,
              f"A code example was split or changed: {url}")
        check([chunk["id"] for chunk in chunks] == indexed[url]["chunk_ids"],
              f"Index manifest has stale chunks: {url}")
        check(indexed[url]["content_hash"] == page["content_hash"],
              f"Index manifest has a stale content hash: {url}")
        all_chunks.extend(chunks)

    check(set(block_counts) >= {"heading", "text", "list", "table", "code"},
          f"A required content type is missing: {block_counts}")
    ids = [chunk["id"] for chunk in all_chunks]
    check(len(ids) == len(set(ids)), "Duplicate chunk IDs were generated.")
    db = collection()
    check(db.count() == len(all_chunks), "Chroma count differs from the index manifest.")
    records = db.get(ids=ids, include=["documents", "metadatas"])
    by_id = {
        chunk_id: (document, metadata)
        for chunk_id, document, metadata in zip(
            records["ids"], records["documents"], records["metadatas"]
        )
    }
    for chunk in all_chunks:
        check(chunk["id"] in by_id, f"Missing Chroma chunk: {chunk['id']}")
        document, metadata = by_id[chunk["id"]]
        check(document == chunk["text"], f"Chroma text mismatch: {chunk['id']}")
        for field in ("url", "title", "heading", "section_url", "kind"):
            check(metadata[field] == chunk[field], f"Chroma {field} mismatch: {chunk['id']}")

    service_example = next(
        (chunk for chunk in all_chunks if chunk["kind"] == "code"
         and chunk["title"] == "Service" and chunk["heading"] == "Defining a Service"
         and chunk["text"].startswith("apiVersion: v1\nkind: Service\n")),
        None,
    )
    check(service_example is not None, "Service YAML example is missing from the index.")
    code_result = answer_question(
        "Show the exact YAML example for defining a Service.",
        retrieved=[service_example], gemini=object(),
    )
    check(code_result["status"] == "answered", "Service code request was refused.")
    check(code_result["code"] == service_example["text"], "Code answer changed YAML whitespace.")
    check(code_result["sources"][0]["url"] == service_example["section_url"],
          "Code answer cited the wrong section.")
    check(AskResponse(**code_result).code_language == "yaml", "API did not expose YAML code.")

    try:
        AskRequest(question="   ")
    except ValidationError:
        pass
    else:
        raise RuntimeError("Blank questions were accepted.")
    for error, expected_status in (
        (DatabaseError("unavailable"), 503),
        (GeminiUnavailableError("busy"), 503),
        (GeminiQuotaError("limit reached"), 503),
        (GeminiServiceError("failed"), 502),
    ):
        with patch("rag_service.api.answer_question", side_effect=error):
            try:
                ask(AskRequest(question="test"))
            except HTTPException as exc:
                check(exc.status_code == expected_status, f"Wrong HTTP status for {error}")
            else:
                raise RuntimeError(f"API did not handle {error}")

    print(f"PASS: {len(listed)} listed URLs, {len(unique)} unique, 11 cached pages, 1 expected 404")
    print("PASS: cleaned content matches cached HTML, including every code example")
    print(f"PASS: {len(all_chunks)} unique, source-linked Chroma chunks; code blocks are whole")
    print("PASS: Service YAML answer preserves indentation and cites its section")
    print("PASS: blank input and simulated database/Gemini failures are handled")
    print("Blocks: " + ", ".join(f"{kind}={count}" for kind, count in sorted(block_counts.items())))


if __name__ == "__main__":
    verify()
