"""HTTP API used by both direct callers and the Streamlit interface."""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from .gemini import (
    GeminiAuthError, GeminiQuotaError, GeminiServiceError, GeminiUnavailableError,
)
from .qa import DatabaseError, answer_question


app = FastAPI(title="Kubernetes Documentation Q&A")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def nonblank(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Question must not be blank")
        return value


class Source(BaseModel):
    page: str
    section: str
    url: str


class AskResponse(BaseModel):
    status: str
    answer: str
    sources: list[Source]
    code: str | None = None
    code_language: str | None = None


@app.post("/ask", response_model=AskResponse, response_model_exclude_none=True)
def ask(request: AskRequest):
    try:
        return answer_question(request.question)
    except (GeminiAuthError, GeminiQuotaError, GeminiUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GeminiServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
