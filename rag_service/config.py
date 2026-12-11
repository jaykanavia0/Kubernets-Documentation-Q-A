"""Paths and fixed model choices for the interview service."""

import os
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
HTML_DIR = DATA_DIR / "html"
CLEAN_DIR = DATA_DIR / "cleaned"
EMBED_DIR = DATA_DIR / "embeddings"
CHROMA_DIR = DATA_DIR / "chroma"
SCRAPE_MANIFEST = DATA_DIR / "scrape_manifest.json"
INDEX_MANIFEST = DATA_DIR / "index_manifest.json"
URLS_FILE = ROOT / "urls.txt"

EMBED_MODEL = "gemini-embedding-001"
ANSWER_MODEL = "gemini-3.8-flash"
FALLBACK_ANSWER_MODEL = "gemini-3.6-flash"
COLLECTION_NAME = "kubernetes_v1_33_docs"

load_dotenv(ROOT / ".env")


class ConfigurationError(RuntimeError):
    """Missing or placeholder local configuration."""


def gemini_api_key() -> str:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key or key == "your_free_tier_key_here":
        raise ConfigurationError(
            "Set GEMINI_API_KEY in .env to a real free-tier key from Google AI Studio. "
            "The copied .env.example contains only a placeholder."
        )
    return key
