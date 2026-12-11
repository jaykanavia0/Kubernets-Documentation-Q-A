# Test runs and saved sample outputs

These are outputs observed from the local service on **2026-12-11**. The interview's labeled question file was not present in the workspace, so no result for that file is claimed here.

## Observed practice-set evaluation

Running `python -m rag_service.evaluate sample_questions.jsonl` scored 10 of 17 questions before Gemini quota was reached: in-scope retrieval hit@5 **9/9 scored** (13 total), out-of-scope correctly refused **1/1 scored** (4 total), and in-scope incorrectly refused **0/9 scored**. Five questions returned Gemini unavailable or timeout errors and were left for retry. This is a partial score on the local practice set, not a full evaluation result.

## Manual UI checks for the remaining questions

The seven questions without a saved evaluator result were then asked in the UI. The observed answer/refusal behavior matched the practice-set labels:

| Question | Observed UI behavior |
| --- | --- |
| What is a Kubernetes Secret used for? | Answered with supported Secret uses. |
| What is the difference between a liveness probe and a readiness probe? | Answered with restart versus traffic-readiness behavior. |
| How can a Pod use a ConfigMap as files? | Answered with ConfigMap volume and volume-mount steps. |
| What is a Service without a selector? | Answered with manually managed EndpointSlices and external backends. |
| What is Kubernetes? | Refused. |
| How much does Amazon EKS cost per hour? | Refused. |
| What is the weather in Mumbai today? | Refused. |

Across the scripted run and these UI checks, all 17 practice questions had an observed answer or refusal matching their expected scope. The pasted UI responses did not include their source links, so these manual checks do not establish retrieval hit@5 or verify citation display.

## Scrape and index snapshot

Inspection of `urls.txt`, `data/scrape_manifest.json`, and `data/index_manifest.json` showed:

| Check | Observed |
| --- | ---: |
| URLs listed | 13 |
| Successful scraped pages | 11 |
| Intentionally broken URL | 1 recorded as `not_found` |
| Indexed pages | 11 |
| Chunk IDs | 471 |
| Unique chunk IDs | 471 |
| Code blocks in cleaned pages | 171 |
| Tables in cleaned pages | 2 |

The 13 listed URLs contain two variants of the same Service page, giving 12 unique page URLs. This snapshot reflects the index manifest after cached feedback text was removed. The chunk-ID check establishes that the saved manifest has no duplicate IDs; it does not by itself prove that a second indexing run or a changed-page replacement worked.

## API samples

All requests below used `POST http://127.0.0.1:8000/ask` with a JSON `question` field.

### Grounded answer

Question: `What is a Pod?`

```json
{
  "status": "answered",
  "answer": "In Kubernetes, a Pod is the smallest deployable unit of computing that you can create and manage. It is a group of one or more containers with shared storage and network resources, as well as a specification for how to run the containers. A Pod models an application-specific 'logical host' where the containers are co-located, co-scheduled, tightly coupled, and run in a shared context.",
  "sources": [
    {
      "page": "Pods",
      "section": "Pods",
      "url": "https://v1-33.docs.kubernetes.io/docs/concepts/workloads/pods/"
    }
  ]
}
```

### Code answer with indentation and source

Question: `Show the exact YAML example for defining a Service.`

The API returned `status: answered`, `code_language: yaml`, and the same text in `answer` and `code`:

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-service
spec:
  selector:
    app.kubernetes.io/name: MyApp
  ports:
    - protocol: TCP
      port: 80
      targetPort: 9376
```

The returned source was **Service → Defining a Service** at `https://v1-33.docs.kubernetes.io/docs/concepts/services-networking/service/#defining-a-service`. The UI displays the `code` field using Streamlit's copyable code block.

### Out-of-scope refusal

Question: `How much does Amazon EKS cost per hour?`

```json
{
  "status": "refused",
  "answer": "The indexed documentation does not cover this question.",
  "sources": []
}
```

### Invalid input

Question: three spaces. The API returned **HTTP 422** with `Question must not be blank`.

## Reproduce and extend

Start the API as described in `README.md`, then use the questions in `sample_questions.jsonl`. For the offline data and index checks, run:

```powershell
python -m rag_service.scrape
python -m rag_service.index
python -m rag_service.verify
```

For measured retrieval and refusal results, run `python -m rag_service.evaluate sample_questions.jsonl` or the interview's supplied labeled file, then record the printed counts and failures in `README.md`. A full scripted evaluation, the offline verifier, a second indexing run, changed-page replacement, and UI source-link display are **not reported as passed** in this file.
