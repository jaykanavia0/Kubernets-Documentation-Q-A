# What broke and how we addressed it

This is a concise record of issues encountered while building and testing the interview service with help from OpenAI Codex. It distinguishes implemented fixes from checks that still need a fresh run.

| Issue encountered | Fix or workaround | Current check |
| --- | --- | --- |
| The fixed URL list contains a duplicate Service page variant and an intentionally missing Pods page. | Canonicalize URLs before scraping, process each unique page once, and record the missing page as `not_found` without stopping the run. | Saved manifest: 11 successful pages and 1 expected 404 from 13 listed URLs. |
| Gemini sometimes returned `503 UNAVAILABLE` under high demand, interrupting indexing or answering. | Bound each request, retry transient failures briefly, cache completed embeddings so indexing can resume, and try a second free-tier Flash model for an answer when the first stays busy. | The retry and fallback paths are implemented; availability still depends on the external service. |
| An API question could take long enough that the Streamlit request timed out. | Limit individual Gemini attempts, disable extra SDK retries, return a clear service error when it remains unavailable, and let the UI show that error. | Later Pod, Service YAML, and refusal requests returned successfully; transient delays can still occur. |
| Documentation feedback controls and text appeared in cleaned pages. | Exclude the site's `#pre-footer` block and re-clean cached HTML without another site request. | **Pending rebuild:** the existing generated cleaned files still contain feedback text. Run `python -m rag_service.scrape`, then `python -m rag_service.index` and `python -m rag_service.verify`. |
| A request for the exact Service YAML produced a flattened, hard-to-copy line because the model rewrote the code. | For explicit code requests, retrieve a code chunk from the index and return its stored text verbatim; render it with `st.code` and a section link. | Live API output on 2026-12-11 preserved the YAML's lines and indentation and cited **Service → Defining a Service**. |

The remaining quality check is the full run of the labeled questions through `rag_service.evaluate`. Its measured counts belong in `README.md`; sample outputs in `TEST_RUNS.md` are not a substitute for those metrics.
