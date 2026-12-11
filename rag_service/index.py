"""Turn cleaned pages into source-linked chunks and index them in Chroma."""

import json
import sys
import time

import chromadb

from .common import read_json, short_hash, write_json
from .config import (
    CHROMA_DIR, CLEAN_DIR, COLLECTION_NAME, EMBED_DIR, EMBED_MODEL,
    INDEX_MANIFEST, SCRAPE_MANIFEST,
)
from .config import ConfigurationError
from .gemini import (
    GeminiAuthError, GeminiQuotaError, GeminiServiceError, GeminiUnavailableError,
    client as gemini_client, embed_text,
)


MAX_CHARS = 2400
MAX_EMBED_CHARS = 3000


def split_large_text(text):
    remaining = text
    while len(remaining) > MAX_CHARS:
        cut = remaining.rfind("\n", MAX_CHARS // 2, MAX_CHARS)
        if cut < 0:
            cut = remaining.rfind(" ", MAX_CHARS // 2, MAX_CHARS)
        if cut < 0:
            cut = MAX_CHARS
        yield remaining[:cut].rstrip()
        remaining = remaining[cut:].lstrip()
    if remaining:
        yield remaining


def make_chunks(page):
    chunks = []
    buffer = []
    heading = page["title"]
    heading_id = ""
    heading_path = [page["title"]]

    def append_chunk(text, kind):
        if not text:
            return
        ordinal = len(chunks)
        chunk_id = short_hash(f"{page['url']}|{heading_id}|{ordinal}|{text}")
        chunks.append({
            "id": chunk_id,
            "text": text,
            "kind": kind,
            "url": page["url"],
            "title": page["title"],
            "heading": heading,
            "heading_path": " > ".join(heading_path),
            "section_url": page["url"] + ("#" + heading_id if heading_id else ""),
            "content_hash": page["content_hash"],
        })

    def flush():
        if buffer:
            append_chunk("\n\n".join(buffer), "text")
            buffer.clear()

    for block in page["blocks"]:
        if block["type"] == "heading":
            flush()
            heading = block["heading"]
            heading_id = block["heading_id"]
            heading_path = block["heading_path"]
            continue
        if block["type"] == "code":
            flush()
            append_chunk(block["text"], "code")
            continue
        for piece in split_large_text(block["text"]):
            if buffer and len("\n\n".join(buffer)) + len(piece) + 2 > MAX_CHARS:
                flush()
            buffer.append(piece)
            if len(piece) >= MAX_CHARS:
                flush()
    flush()
    return chunks


def collection():
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    database = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return database.get_or_create_collection(
        name=COLLECTION_NAME,
        configuration={"hnsw": {"space": "cosine"}},
        embedding_function=None,
    )


def embed_chunk(gemini, chunk):
    EMBED_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = EMBED_DIR / f"{chunk['id']}.json"
    if cache_path.exists():
        cached = read_json(cache_path, {})
        if cached.get("model") == EMBED_MODEL and cached.get("vector"):
            return cached["vector"]
    input_text = (
        f"{chunk['title']}\n{chunk['heading_path']}\n{chunk['text']}"
    )[:MAX_EMBED_CHARS]
    vector = embed_text(gemini, input_text, "RETRIEVAL_DOCUMENT")
    write_json(cache_path, {"model": EMBED_MODEL, "vector": vector})
    time.sleep(1.1)  # Pace standard API requests on the free tier.
    return vector


def index():
    if not SCRAPE_MANIFEST.exists():
        raise RuntimeError("No scraped pages found. Run python -m rag_service.scrape first.")

    scrape_manifest = read_json(SCRAPE_MANIFEST, {})
    if not any(item.get("status") == "ok" for item in scrape_manifest.values()):
        raise RuntimeError("No successfully scraped pages are available to index.")

    db = collection()
    manifest = read_json(INDEX_MANIFEST, {})
    gemini = None
    successful_urls = set()

    for requested_url, scrape_info in scrape_manifest.items():
        if scrape_info.get("status") != "ok":
            continue
        cleaned_path = CLEAN_DIR / f"{short_hash(requested_url)}.json"
        if not cleaned_path.exists():
            print(f"SKIP missing cleaned data: {requested_url}")
            continue
        page = read_json(cleaned_path, {})
        source_url = page["url"]
        successful_urls.add(source_url)
        previous = manifest.get(source_url, {})
        old_ids = previous.get("chunk_ids", [])
        if (
            previous.get("content_hash") == page["content_hash"]
            and previous.get("embedding_model") == EMBED_MODEL
            and old_ids
            and len(db.get(ids=old_ids)["ids"]) == len(old_ids)
        ):
            print(f"UNCHANGED {source_url}: {len(old_ids)} chunks")
            continue

        chunks = make_chunks(page)
        if not chunks:
            print(f"SKIP empty page: {source_url}")
            continue
        if gemini is None:
            gemini = gemini_client()
        vectors = [embed_chunk(gemini, chunk) for chunk in chunks]
        db.upsert(
            ids=[chunk["id"] for chunk in chunks],
            embeddings=vectors,
            documents=[chunk["text"] for chunk in chunks],
            metadatas=[
                {
                    "url": chunk["url"],
                    "title": chunk["title"],
                    "heading": chunk["heading"],
                    "heading_path": chunk["heading_path"],
                    "section_url": chunk["section_url"],
                    "kind": chunk["kind"],
                    "content_hash": chunk["content_hash"],
                }
                for chunk in chunks
            ],
        )
        new_ids = [chunk["id"] for chunk in chunks]
        stale_ids = [chunk_id for chunk_id in old_ids if chunk_id not in new_ids]
        if stale_ids:
            db.delete(ids=stale_ids)
        manifest[source_url] = {
            "content_hash": page["content_hash"],
            "embedding_model": EMBED_MODEL,
            "chunk_ids": new_ids,
        }
        write_json(INDEX_MANIFEST, manifest)
        print(f"INDEXED {source_url}: {len(chunks)} chunks")

    for source_url in list(manifest):
        if source_url not in successful_urls:
            old_ids = manifest[source_url].get("chunk_ids", [])
            if old_ids:
                db.delete(ids=old_ids)
            del manifest[source_url]
            write_json(INDEX_MANIFEST, manifest)
            print(f"REMOVED unavailable page: {source_url}")
    print(f"Index ready: {db.count()} chunks")


def main():
    try:
        index()
    except (ConfigurationError, GeminiAuthError) as exc:
        print(f"Indexing stopped: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    except GeminiQuotaError as exc:
        print(f"Indexing paused: {exc}", file=sys.stderr)
        print("Run the same command after the quota resets; completed work is cached.", file=sys.stderr)
        raise SystemExit(1) from exc
    except GeminiUnavailableError as exc:
        print(f"Indexing paused: {exc}", file=sys.stderr)
        print("Run the same command shortly; completed embeddings are cached.", file=sys.stderr)
        raise SystemExit(1) from exc
    except (GeminiServiceError, RuntimeError) as exc:
        print(f"Indexing stopped: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
