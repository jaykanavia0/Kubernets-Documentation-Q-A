"""Minimal interface; all question-answering logic stays in the API."""

import os

import requests
import streamlit as st


API_URL = os.getenv("RAG_API_URL", "http://127.0.0.1:8000/ask")

st.set_page_config(page_title="Kubernetes documentation Q&A")
st.title("Kubernetes documentation Q&A")
st.caption("Answers use only the indexed Kubernetes v1.33 pages.")

with st.form("question_form"):
    question = st.text_input("Question", placeholder="What is a Kubernetes Service?")
    submitted = st.form_submit_button("Ask")

if submitted:
    if not question.strip():
        st.warning("Enter a question.")
    else:
        try:
            response = requests.post(API_URL, json={"question": question}, timeout=120)
            response.raise_for_status()
            result = response.json()
        except requests.RequestException as exc:
            detail = ""
            if exc.response is not None:
                try:
                    detail = exc.response.json().get("detail", "")
                except ValueError:
                    detail = exc.response.text
            if exc.response is not None and exc.response.status_code == 503:
                st.warning(detail or "Service temporarily unavailable. Please retry shortly.")
            else:
                st.error(f"API request failed: {detail or exc}")
        else:
            if result["status"] == "refused":
                st.warning("Refused: " + result["answer"])
            else:
                if result.get("code"):
                    st.code(result["code"], language=result.get("code_language") or "text")
                else:
                    st.write(result["answer"])
                st.subheader("Sources")
                for source in result["sources"]:
                    st.markdown(
                        f"- [{source['page']} — {source['section']}]({source['url']})"
                    )
