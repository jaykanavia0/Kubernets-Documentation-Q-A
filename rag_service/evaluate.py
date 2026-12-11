"""Evaluate retrieval and refusal using labeled CSV, JSON, or JSONL questions."""

import argparse
import csv
import json
from pathlib import Path

from .common import canonical_url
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


def source_hit(chunks, urls, section):
    for chunk in chunks[:5]:
        for url in urls:
            if canonical_url(chunk["url"]) != canonical_url(url):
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


def evaluate(path):
    rows = load_rows(path)
    if not rows:
        raise ValueError("The labeled question file is empty.")
    gemini = gemini_client()
    in_scope = 0
    hits = 0
    out_scope = 0
    correct_refusals = 0
    false_refusals = 0
    failures = []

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

        try:
            code_request = asks_for_code(question)
            chunks = retrieve(
                question, top_k=20 if code_request else 6,
                gemini=gemini, code_only=code_request,
            )
            response = answer_question(question, retrieved=chunks, gemini=gemini)
        except GeminiQuotaError:
            print(f"Gemini quota reached after {number - 1} questions. Partial results follow.")
            break
        except GeminiServiceError as exc:
            failures.append(f"{number}. {question}\n   Gemini error: {exc}")
            continue

        retrieved_urls = [chunk["section_url"] for chunk in chunks[:5]]
        if answerable:
            in_scope += 1
            hit = source_hit(chunks, urls, row.get("expected_section", ""))
            hits += int(hit)
            refused = response["status"] == "refused"
            false_refusals += int(refused)
            if not hit or refused:
                failures.append(
                    f"{number}. {question}\n"
                    f"   Expected: {urls}, section={row.get('expected_section', '')!r}\n"
                    f"   Top-5: {retrieved_urls}\n"
                    f"   Result: {response['status']}"
                )
        else:
            out_scope += 1
            refused = response["status"] == "refused"
            correct_refusals += int(refused)
            if not refused:
                failures.append(
                    f"{number}. {question}\n"
                    f"   Expected refusal; got: {response['answer']}\n"
                    f"   Sources: {response['sources']}"
                )

    print(f"In-scope retrieval hit@5: {hits}/{in_scope}" if in_scope else "In-scope retrieval hit@5: n/a")
    print(f"Out-of-scope correctly refused: {correct_refusals}/{out_scope}" if out_scope else "Out-of-scope correctly refused: n/a")
    print(f"In-scope incorrectly refused: {false_refusals}/{in_scope}" if in_scope else "In-scope incorrectly refused: n/a")
    print(f"Failures ({len(failures)}):")
    for failure in failures:
        print(failure)


def main():
    parser = argparse.ArgumentParser(description="Evaluate retrieval and refusal")
    parser.add_argument("questions", type=Path, help="Labeled .csv, .json, or .jsonl file")
    args = parser.parse_args()
    evaluate(args.questions)


if __name__ == "__main__":
    main()
