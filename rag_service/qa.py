"""Retrieval and evidence-bound answer generation."""

import re

from .gemini import client as gemini_client, decide_answer, embed_text
from .index import collection


class DatabaseError(Exception):
    pass


def retrieve(question, top_k=6, gemini=None, code_only=False):
    try:
        db = collection()
        count = db.count()
    except Exception as exc:
        raise DatabaseError(f"Chroma database is unavailable: {exc}") from exc
    if count == 0:
        raise DatabaseError("The index is empty. Run scraping and indexing first.")

    gemini = gemini or gemini_client()
    query_vector = embed_text(gemini, question, "QUESTION_ANSWERING")
    try:
        result = db.query(
            query_embeddings=[query_vector],
            n_results=min(top_k, count),
            include=["documents", "metadatas", "distances"],
            where={"kind": "code"} if code_only else None,
        )
    except Exception as exc:
        raise DatabaseError(f"Chroma search failed: {exc}") from exc

    rows = []
    for chunk_id, text, metadata, distance in zip(
        result["ids"][0],
        result["documents"][0],
        result["metadatas"][0],
        result["distances"][0],
    ):
        rows.append({
            "id": chunk_id,
            "text": text,
            "title": metadata["title"],
            "heading": metadata["heading"],
            "heading_path": metadata["heading_path"],
            "kind": metadata["kind"],
            "url": metadata["url"],
            "section_url": metadata["section_url"],
            "distance": distance,
        })
    return rows


def asks_for_code(question):
    return bool(
        re.search(r"\b(show|give|provide|display|print|copy|write|paste)\b", question, re.I)
        and re.search(r"\b(code|yaml|json|manifest|snippet|command)\b", question, re.I)
    )


def source_code_answer(question, chunks):
    words = set(re.findall(r"[a-z][a-z0-9-]*", question.lower()))
    words -= {
        "show", "give", "provide", "display", "print", "copy", "write", "paste",
        "the", "a", "an",
        "for", "of", "to", "in", "with", "me", "exact", "code", "yaml", "json",
        "manifest", "snippet", "command", "example", "please", "kubernetes",
    }
    wants_yaml = bool(re.search(r"\byaml\b", question, re.I))
    wants_json = bool(re.search(r"\bjson\b", question, re.I))
    candidates = []
    for position, chunk in enumerate(chunks):
        if chunk.get("kind") != "code":
            continue
        code = chunk["text"]
        if wants_yaml and not re.search(r"(?m)^apiVersion:\s*\S+", code):
            continue
        if wants_json and not code.lstrip().startswith("{"):
            continue
        heading_words = set(re.findall(r"[a-z][a-z0-9-]*", chunk["heading_path"].lower()))
        title_words = set(re.findall(r"[a-z][a-z0-9-]*", chunk["title"].lower()))
        if not words.intersection(heading_words | title_words):
            continue
        code_words = set(re.findall(r"[a-z][a-z0-9-]*", code[:1000].lower()))
        score = (
            3 * len(words & heading_words)
            + 2 * len(words & title_words)
            + len(words & code_words)
        )
        candidates.append((score, -position, chunk))

    if not candidates:
        return {
            "status": "refused",
            "answer": "The indexed documentation does not contain a matching code example.",
            "sources": [],
        }

    chunk = max(candidates, key=lambda item: item[:2])[2]
    if wants_yaml or re.search(r"(?m)^apiVersion:\s*\S+", chunk["text"]):
        language = "yaml"
    elif wants_json:
        language = "json"
    else:
        language = "text"
    return {
        "status": "answered",
        "answer": chunk["text"],
        "code": chunk["text"],
        "code_language": language,
        "sources": [{
            "page": chunk["title"],
            "section": chunk["heading"],
            "url": chunk["section_url"],
        }],
    }


def answer_question(question, retrieved=None, gemini=None):
    gemini = gemini or gemini_client()
    code_request = asks_for_code(question)
    chunks = retrieved if retrieved is not None else retrieve(
        question, top_k=20 if code_request else 6, gemini=gemini,
        code_only=code_request,
    )
    if not chunks:
        return {
            "status": "refused",
            "answer": "The indexed documentation does not cover this question.",
            "sources": [],
        }

    if code_request:
        return source_code_answer(question, chunks)

    decision = decide_answer(gemini, question, chunks)
    if decision.status == "refused":
        return {
            "status": "refused",
            "answer": "The indexed documentation does not cover this question.",
            "sources": [],
        }
    if decision.status != "answered":
        raise ValueError(f"Unexpected model decision: {decision.status}")

    by_id = {chunk["id"]: chunk for chunk in chunks}
    citation_ids = list(dict.fromkeys(decision.citation_ids))
    if not decision.answer.strip() or not citation_ids or any(
        chunk_id not in by_id for chunk_id in citation_ids
    ):
        return {
            "status": "refused",
            "answer": "The indexed documentation does not provide enough evidence for an answer.",
            "sources": [],
        }

    sources = []
    seen_sections = set()
    for chunk_id in citation_ids:
        chunk = by_id[chunk_id]
        if chunk["section_url"] in seen_sections:
            continue
        seen_sections.add(chunk["section_url"])
        sources.append({
            "page": chunk["title"],
            "section": chunk["heading"],
            "url": chunk["section_url"],
        })
    return {"status": "answered", "answer": decision.answer.strip(), "sources": sources}
