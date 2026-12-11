# Test runs and saved sample outputs

These are outputs observed from the local service on **2026-12-11**. They are smoke checks, not an evaluation score. The interview's labeled question file was not present in the workspace, so retrieval hit@5 and refusal-rate totals are not claimed here.

## Scrape and index snapshot

Inspection of `urls.txt`, `data/scrape_manifest.json`, and `data/index_manifest.json` showed:

| Check | Observed |
| --- | ---: |
| URLs listed | 13 |
| Successful scraped pages | 11 |
| Intentionally broken URL | 1 recorded as `not_found` |
| Indexed pages | 11 |
| Chunk IDs | 482 |
| Unique chunk IDs | 482 |
| Code blocks in cleaned pages | 171 |
| Tables in cleaned pages | 2 |

The 13 listed URLs contain two variants of the same Service page, giving 12 unique page URLs. The chunk-ID check establishes that the saved manifest has no duplicate IDs; it does not by itself prove that a second indexing run or a changed-page replacement worked.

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

For measured retrieval and refusal results, run `python -m rag_service.evaluate sample_questions.jsonl` or the interview's supplied labeled file, then record the printed counts and failures in `README.md`. The full evaluation, offline verifier, second indexing run, changed-page replacement, and interactive UI behavior are **not reported as passed** in this file.
