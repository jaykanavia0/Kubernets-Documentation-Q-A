# Kubernetes documentation Q&A

A small retrieval-augmented generation (RAG) service over the fixed Kubernetes v1.33 pages in [urls.txt](urls.txt). It scrapes and cleans those pages, builds a local semantic index, and answers questions only when the indexed content supports an answer. Responses include page and section links; unsupported questions receive an explicit refusal.

## Demo video

[Watch the scraping, indexing, and Q&amp;A walkthrough](https://drive.google.com/file/d/1aTSLBUx1OaoGOK2h0aJHtIu8pQgGVNw-/view?usp=sharing).

## Design choices

| Component       | Choice                                                         | Reason                                                                                            |
| --------------- | -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Scraping        | Python, Requests, Beautiful Soup                               | Polite fetching and structured extraction of headings, lists, tables, notes, and exact code text. |
| Semantic search | Gemini `gemini-embedding-001` and persistent ChromaDB        | Retrieval across the fixed page set without a separate database server.                           |
| Answering       | Gemini `gemini-3.8-flash` with `gemini-3.6-flash` fallback | Structured answers constrained to retrieved excerpts.                                             |
| API             | FastAPI                                                        | Input validation and clear response and error statuses.                                           |
| Interface       | Streamlit                                                      | A minimal form that calls the API.                                                                |

## Setup

Requires Python 3.11 or newer, internet access, and a Gemini API key. Use a project with free-tier access; the service does not require a locally downloaded model. From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On macOS or Linux, activate with `source .venv/bin/activate` and copy the example with `cp .env.example .env`. Set `GEMINI_API_KEY` in `.env`. Local credentials, the virtual environment, and generated index data are excluded from Git.

## Build the index

```powershell
python -m rag_service.scrape
python -m rag_service.index
```

The scraper checks `robots.txt`, rate limits requests, deduplicates the two Service URL variants, and records the intentionally missing page. It reuses cached HTML on a normal rerun. To check the site for changed content, run:

```powershell
python -m rag_service.scrape --refresh
python -m rag_service.index
```

Indexing skips unchanged pages and replaces old chunks when a page changes. Completed embeddings are cached, so an interrupted indexing run can resume with the same command.

## Run the service

Start the API:

```powershell
python -m uvicorn rag_service.api:app --host 127.0.0.1 --port 8000
```

In a second terminal, start the interface:

```powershell
python -m streamlit run ui.py
```

Open the Streamlit URL printed in the terminal. The interface calls the API and contains no retrieval or answer logic. Interactive API documentation is available at [localhost:8000/docs](http://127.0.0.1:8000/docs).

## API

`POST /ask` accepts:

```json
{"question": "What is a Kubernetes Service?"}
```

An answered response contains `status: "answered"`, an `answer`, and `sources` with page, section, and URL. An unsupported question returns HTTP 200 with `status: "refused"` and `sources: []`. Invalid input returns HTTP 422; database or temporarily unavailable model failures return HTTP 503; other model failures return HTTP 502. Measured response examples are in [TEST_RUNS.md](TEST_RUNS.md).

The model sees only retrieved chunks. Its response must cite chunk IDs supplied by retrieval; the API rejects answers with missing or invented IDs. Gemini Search grounding is not enabled.

For an explicit request to show code, YAML, or JSON, the API returns a matching indexed code block verbatim in `answer` and `code`, with `code_language` and its source section. The interface displays it in a copyable code block. If no matching indexed example is found, the API refuses.

## Evaluation

Run the offline consistency checks after scraping and indexing:

```powershell
python -m rag_service.verify
```

The verifier compares cleaned pages with cached HTML, checks exact code text and intact code chunks, checks Chroma records and source metadata, and exercises input and error handling without model calls.

For question-level evaluation, use the included labeled practice set or another CSV, JSON, or JSONL file:

```powershell
python -m rag_service.evaluate sample_questions.jsonl
# Or: python -m rag_service.evaluate path/to/labeled_questions.csv
```

Each row needs `question`, `in_scope`, and an `expected_url` for answerable questions; `expected_section` is optional. The script prints progress for each question and reports retrieval hit@5, correctly refused out-of-scope questions, false refusals, and individual failures. It saves completed results under the ignored `data/` folder. If Gemini reaches a free-tier limit or times out, run the same command later: completed questions are skipped, while unfinished questions are retried. A partial run is labeled `PARTIAL` and shows how many questions were scored. Changing the question file, index, or model starts a new evaluation.

### Observed practice-set results (2026-12-11)

| Measure                        |            Observed result |
| ------------------------------ | -------------------------: |
| Questions scored               |                      10/17 |
| In-scope retrieval hit@5       | 9/9 scored (13 in the set) |
| Out-of-scope correctly refused |  1/1 scored (4 in the set) |
| In-scope incorrectly refused   |                 0/9 scored |

Five questions returned Gemini unavailable or timeout errors; the run then stopped at a quota error before scoring the final two. The metrics use only scored questions, so they do not represent accuracy on all 17. The interview's labeled question file was not supplied with this repository.

The seven questions without a saved evaluator result were also asked through the UI. Their four in-scope answers matched the indexed documentation, and their three out-of-scope questions were refused. Together, the scripted run and these manual checks exercised answer/refusal behavior on all 17 practice questions. The pasted UI results did not show source links, so the measured retrieval score remains the scripted **9/9 scored**, and citation display for those seven UI checks was not verified from the transcript.

### Observed local checks (2026-12-11)

| Check           | Observed result                                                                                                |
| --------------- | -------------------------------------------------------------------------------------------------------------- |
| URL handling    | 13 listed URLs became 12 unique URLs; 11 pages were saved and the intended broken URL was recorded as missing. |
| Index snapshot  | 11 pages and 471 unique chunk IDs in the saved manifest after cached-page cleanup.                             |
| Grounded answer | “What is a Pod?” returned an answer with a Pods source.                                                      |
| Exact code      | The Service YAML request returned indented code and a Defining a Service source.                               |
| Refusal         | The Amazon EKS pricing question returned `status: "refused"` with no sources.                                |
| Invalid input   | A blank question returned HTTP 422.                                                                            |

These are smoke checks, documented with outputs in [TEST_RUNS.md](TEST_RUNS.md). The task's labeled question file was not included, so its retrieval score is not reported. [WHAT_BROKE.md](WHAT_BROKE.md) records development issues and fixes.

## Design details

The scraper stores article blocks with heading IDs. Code is extracted from each pre element without trimming or normalizing its whitespace. Chunks stay within sections, and code blocks are kept whole. Each Chroma record stores its page and section link.

A cleaned-content hash determines whether a page needs reindexing. New chunks are inserted before old chunks are deleted. If indexing stops mid-page, the prior manifest remains, so the next run can finish that page. Embeddings use Gemini's RETRIEVAL_DOCUMENT task type for chunks and QUESTION_ANSWERING for queries, as described in the [embedding documentation](https://aistudio.google.com/docs/embeddings).

## Limitations and possible improvements

- Semantic retrieval and model refusal can make mistakes; use the supplied labeled questions to inspect misses and tune chunk size or retrieval cutoff.
- Very long code blocks remain intact in storage, but only their first 3,000 characters are sent for embedding to stay within the model input limit.
- If the Kubernetes site changes its article markup, the extraction selector may need updating.
- Free-tier quotas or model demand can delay indexing and evaluation; cached embeddings make retries resumable.

## AI assistance

I used OpenAI Codex to help plan, implement, debug, and document this project. The evaluation results above are from a local run of the service.
