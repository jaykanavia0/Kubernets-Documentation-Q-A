"""Evaluate retrieval and refusal using labeled CSV, JSON, or JSONL questions."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from .common import canonical_url, read_json, write_json
from .config import (
    ANSWER_MODEL, DATA_DIR, EMBED_MODEL, FALLBACK_ANSWER_MODEL,
    INDEX_MANIFEST, SCRAPE_MANIFEST,
)
from .gemini import GeminiQuotaError, GeminiServiceError, client as gemini_client
from .qa import answer_question, asks_for_code, retrieve


def load_rows(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    if path.suffix.lower() == ".jsonl":
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data["questions"] if isinstance(data, dict) else data
    raise ValueError("Question file must be .csv, .json, or .jsonl")


def as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"true", "yes", "1", "in_scope", "answerable"}:
        return True
    if normalized in {"false", "no", "0", "out_of_scope", "unanswerable"}:
        return False
    raise ValueError(f"Invalid in_scope label: {value!r}")


def expected_urls(row):
    value = next(
        (row[key] for key in ("expected_urls", "expected_url", "source_url", "expected_source", "source")
         if row.get(key)),
        None,
    )
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str) and value.lstrip().startswith("["):
        return [str(item) for item in json.loads(value)]
    return [str(value)]


def source_hit(chunks, urls, section, redirects=None):
    redirects = redirects or {}
    for chunk in chunks[:5]:
        for url in urls:
            expected = canonical_url(url)
            expected = redirects.get(expected, expected)
            if canonical_url(chunk["url"]) != expected:
                continue
            if not section:
                return True
            section_text = str(section).strip().lower()
            if (
                section_text in chunk["heading"].lower()
                or chunk["section_url"].lower().endswith("#" + section_text.lstrip("#"))
            ):
                return True
    return False


def checkpoint_path(path):
    """Separate saved results when questions, index, or models change."""
    digest = hashlib.sha256()
    for content in (
        path.read_bytes(),
        INDEX_MANIFEST.read_bytes() if INDEX_MANIFEST.exists() else b"",
        f"{EMBED_MODEL}|{ANSWER_MODEL}|{FALLBACK_ANSWER_MODEL}".encode("utf-8"),
    ):
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return DATA_DIR / f"evaluation_{digest.hexdigest()[:16]}.json"


def evaluate(path):
    rows = load_rows(path)
    if not rows:
        raise ValueError("The labeled question file is empty.")

    questions = []
    for number, row in enumerate(rows, start=1):
        question = str(row.get("question") or row.get("query") or "").strip()
        if not question:
            raise ValueError(f"Row {number} has no question.")
        label = row.get("in_scope", row.get("answerable", row.get("label")))
        if label is None:
            raise ValueError(f"Row {number} has no in_scope or answerable label.")
        answerable = as_bool(label)
        urls = expected_urls(row)
        if answerable and not urls:
            raise ValueError(f"Row {number} needs an expected_url to measure retrieval accuracy.")
        questions.append((question, answerable, urls, row.get("expected_section", "")))

    saved_path = checkpoint_path(path)
    saved = read_json(saved_path, {"results": {}})
    results = saved.get("results", {})
    if not isinstance(results, dict):
        raise ValueError(f"Invalid evaluation checkpoint: {saved_path}")
    scrape_manifest = read_json(SCRAPE_MANIFEST, {})
    redirects = {
        canonical_url(requested): canonical_url(entry["source_url"])
        for requested, entry in scrape_manifest.items()
        if entry.get("status") == "ok" and entry.get("source_url")
    }
    gemini = None
    current_errors = []
    interrupted = False
    print(f"Evaluating {len(questions)} questions; progress saved in {saved_path}", flush=True)

    for number, (question, answerable, urls, section) in enumerate(questions, start=1):
        key = str(number)
        if key in results and results[key].get("question") == question:
            if answerable and not section:
                cached_chunks = [
                    {"url": url, "section_url": url, "heading": ""}
                    for url in results[key]["top5"]
                ]
                corrected_hit = source_hit(cached_chunks, urls, "", redirects)
                if corrected_hit != results[key]["hit"]:
                    results[key]["hit"] = corrected_hit
                    write_json(saved_path, {"results": results})
            print(f"[{number}/{len(questions)}] Cached: {question}", flush=True)
            continue
        print(f"[{number}/{len(questions)}] Retrieving: {question}", flush=True)
        try:
            if gemini is None:
                gemini = gemini_client()
            code_request = asks_for_code(question)
            chunks = retrieve(
                question, top_k=20 if code_request else 6,
                gemini=gemini, code_only=code_request,
            )
            print(f"[{number}/{len(questions)}] Answering...", flush=True)
            response = answer_question(question, retrieved=chunks, gemini=gemini)
        except GeminiQuotaError:
            print(f"[{number}/{len(questions)}] Gemini quota reached; saved results are preserved.", flush=True)
            interrupted = True
            break
        except GeminiServiceError as exc:
            current_errors.append(f"{number}. {question}\n   Gemini error: {exc}")
            print(f"[{number}/{len(questions)}] Gemini error; will retry on next run: {exc}", flush=True)
            continue

        retrieved_urls = [chunk["section_url"] for chunk in chunks[:5]]
        results[key] = {
            "question": question,
            "hit": source_hit(chunks, urls, section, redirects) if answerable else None,
            "status": response["status"],
            "answer": response["answer"],
            "sources": response["sources"],
            "top5": retrieved_urls,
        }
        write_json(saved_path, {"results": results})
        print(f"[{number}/{len(questions)}] Saved: {response['status']}", flush=True)

    in_scope_total = sum(answerable for _, answerable, _, _ in questions)
    out_scope_total = len(questions) - in_scope_total
    in_scope_done = sum(answerable and str(number) in results for number, (_, answerable, _, _) in enumerate(questions, 1))
    out_scope_done = sum(not answerable and str(number) in results for number, (_, answerable, _, _) in enumerate(questions, 1))
    hits = sum(bool(results[str(number)]["hit"]) for number, (_, answerable, _, _) in enumerate(questions, 1) if answerable and str(number) in results)
    correct_refusals = sum(results[str(number)]["status"] == "refused" for number, (_, answerable, _, _) in enumerate(questions, 1) if not answerable and str(number) in results)
    false_refusals = sum(results[str(number)]["status"] == "refused" for number, (_, answerable, _, _) in enumerate(questions, 1) if answerable and str(number) in results)
    failures = list(current_errors)
    for number, (question, answerable, urls, section) in enumerate(questions, start=1):
        result = results.get(str(number))
        if result is None:
            continue
        if answerable and (not result["hit"] or result["status"] == "refused"):
            failures.append(
                f"{number}. {question}\n"
                f"   Expected: {urls}, section={section!r}\n"
                f"   Top-5: {result['top5']}\n"
                f"   Result: {result['status']}"
            )
        elif not answerable and result["status"] != "refused":
            failures.append(
                f"{number}. {question}\n"
                f"   Expected refusal; got: {result['answer']}\n"
                f"   Sources: {result['sources']}"
            )

    completed = in_scope_done + out_scope_done
    print(f"Evaluation {'complete' if completed == len(questions) else 'PARTIAL'}: {completed}/{len(questions)} questions scored.")
    print(f"In-scope retrieval hit@5: {hits}/{in_scope_done} scored ({in_scope_total} total)" if in_scope_done else f"In-scope retrieval hit@5: n/a (0/{in_scope_total} scored)")
    print(f"Out-of-scope correctly refused: {correct_refusals}/{out_scope_done} scored ({out_scope_total} total)" if out_scope_done else f"Out-of-scope correctly refused: n/a (0/{out_scope_total} scored)")
    print(f"In-scope incorrectly refused: {false_refusals}/{in_scope_done} scored" if in_scope_done else "In-scope incorrectly refused: n/a")
    print(f"Failures ({len(failures)}):")
    for failure in failures:
        print(failure)
    if interrupted or completed < len(questions):
        print("Run the same command later; saved questions will be skipped and unfinished questions retried.")


def main():
    parser = argparse.ArgumentParser(description="Evaluate retrieval and refusal")
    parser.add_argument("questions", type=Path, help="Labeled .csv, .json, or .jsonl file")
    args = parser.parse_args()
    evaluate(args.questions)


if __name__ == "__main__":
    main()
