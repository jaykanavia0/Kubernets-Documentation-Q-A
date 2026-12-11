# Interview verification checklist

Run these commands from the repository root with the virtual environment active. They use the free Gemini tier. The offline verification command makes no Gemini or documentation-site requests.

## Current audit snapshot

On 2026-12-10, the saved manifests showed 11 successful pages, the expected 404, and 482 unique chunk IDs across 11 indexed pages. The raw HTML and cleaned data each contained 171 code blocks; 51 `Note:`/`Caution:` headings and 2 tables were also present. The running API answered “What is a Pod?” and “What is a Kubernetes Service?” with source links, refused an EKS pricing question with empty sources, and returned HTTP 422 for a blank question. The Streamlit server health endpoint returned HTTP 200. Its form was not interactively checked. The saved cleaned pages still contain feedback text until the three commands below are run; the code now removes it during cached re-cleaning. These observations are smoke checks, not a full evaluation score.

## 1. Refresh local results after code changes

```powershell
python -m rag_service.scrape
python -m rag_service.index
python -m rag_service.verify
```

The scraper should report **13 listed URLs, 12 unique URLs**, use `RECLEANED` or `CACHED` for 11 pages, and skip the intentional 404. `verify` should print five `PASS` lines. It checks that the cached HTML, cleaned blocks, all code examples, generated chunks, source links, index manifest, and Chroma records agree. It also checks that a Service YAML answer keeps its indentation and section citation, plus blank input and simulated database/Gemini failures, without calling Gemini. If it reports stale cleaned content, run the scraper; if it reports a stale index, run the indexer. The scraper removes the documentation site's feedback block when it re-cleans cached HTML.

Restart the API after reindexing, then repeat the live questions so the running service uses the refreshed index.

## 2. Check every requirement

| Requirement | How to check | Passing result |
| --- | --- | --- |
| Duplicate and broken URLs | `python -m rag_service.scrape` | 13 listed, 12 unique; missing URL logged as 404; 11 successful pages |
| Polite scraping and cache | Inspect `PoliteSession` in `rag_service/scrape.py`; rerun scraper | `robots.txt` is checked, requests are paced, successful cached pages are not refetched |
| Useful structure and clean page | `python -m rag_service.verify`; inspect one file in `data/cleaned/` | Heading, text, list, table, and code blocks exist; no `Feedback` heading or page clutter |
| Exact code examples | `python -m rag_service.verify` | Every cleaned code block matches the corresponding cached HTML `<pre>` text exactly |
| Chunks and source sections | `python -m rag_service.verify` | Every chunk has page and section metadata; code blocks remain whole |
| Semantic index | `python -m rag_service.verify` | Chroma contains the manifest's unique chunks and their metadata |
| Idempotent indexing | Run `python -m rag_service.index` twice | Second run prints `UNCHANGED` for each page and the chunk count stays the same |
| Changed page replacement | Run `python -m rag_service.scrape --refresh`, then index if a page changed; inspect `index.py` | Changed pages get new chunks, old IDs are deleted, and count has no duplicates. A live change cannot be forced on the documentation site. |
| Grounded answer and citations | Ask the in-scope questions below through the API or UI | `status: answered`; answer is supported by the cited page; each source has page, section, URL |
| Refusal | Ask the out-of-scope questions below | `status: refused`, clear refusal text, `sources: []` |
| Bad input | Send a blank question with the command below | HTTP 422 |
| Database and Gemini failures | `python -m rag_service.verify`; check a real failure if one occurs | Simulated database/unavailable gives HTTP 503; other Gemini failures give HTTP 502 |
| Evaluation | `python -m rag_service.evaluate sample_questions.jsonl` | Retrieval hit@5, correct refusals, false refusals, and individual failures are printed |
| Simple UI calls the API | Run `python -m streamlit run ui.py`; ask one in-scope and one out-of-scope question | Answer and clickable sources, or a visible `Refused` warning; `ui.py` calls `/ask` |
| Packaging and submission | Follow `README.md` on a clean machine | Working setup; actual evaluation counts in README; public GitHub URL and demo video URL ready |

The code path for changed-page replacement is present, but this checklist does not claim it was exercised by a real changed web page. Error mapping is tested with simulated failures; a real service outage was not induced.

## 3. Question set

`sample_questions.jsonl` contains 13 answerable and 4 out-of-scope questions with labels and expected source pages. Run the whole file only when your free-tier quota allows it. These are practice questions; the interview's labeled questions were not included in this workspace. When you receive that file, pass its path to `rag_service.evaluate` and record its measured results in `README.md`.

Try these additional questions in the UI to check wording and citations:

| Question | Expected behavior |
| --- | --- |
| What is a Pod? | Answer citing the Pods page |
| What is a Kubernetes Service? | Answer citing the Service page |
| What does a ConfigMap store? | Answer citing ConfigMaps |
| Why does a startup probe delay liveness checks? | Answer citing the probes page |
| What happens to Service endpoints when a Pod is not ready? | Answer only if retrieved text supports it, with the relevant Service or probe section |
| Which Secret type is used for TLS? | Answer citing Secrets |
| What does a Deployment rollout do? | Answer citing Deployments |
| Show the exact YAML example for defining a Service. | Copyable YAML block with the original indentation and a Defining a Service citation |
| How do I install Helm? | Refusal |
| How much does Amazon EKS cost per hour? | Refusal |
| What is Kubernetes? | Refusal if the indexed excerpts do not define Kubernetes directly |
| What is the weather today? | Refusal |

Answers may use different wording, but they must stay within the cited content. A response with a plausible answer and an unrelated citation is a failure.

## 4. Direct API checks

Start the API in one terminal:

```powershell
python -m uvicorn rag_service.api:app --host 127.0.0.1 --port 8000
```

Then send requests from another terminal:

```powershell
$body = @{ question = 'What is a Pod?' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/ask -Method Post -ContentType 'application/json' -Body $body

$body = @{ question = 'Show the exact YAML example for defining a Service.' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/ask -Method Post -ContentType 'application/json' -Body $body

$body = @{ question = 'How much does Amazon EKS cost per hour?' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/ask -Method Post -ContentType 'application/json' -Body $body

$body = @{ question = '   ' } | ConvertTo-Json
try { Invoke-RestMethod http://127.0.0.1:8000/ask -Method Post -ContentType 'application/json' -Body $body } catch { [int]$_.Exception.Response.StatusCode }
```

For the demo video, show the scraper's duplicate/404 handling, the indexer's final count, one answer with a source section, and one refusal. Do not publish `.env` or your API key.
