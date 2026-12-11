"""Fetch and clean only the documentation pages listed in urls.txt."""

import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

from .common import canonical_url, read_json, short_hash, write_json
from .config import CLEAN_DIR, HTML_DIR, SCRAPE_MANIFEST, URLS_FILE


USER_AGENT = "InterviewDocsRAG/1.0 (fixed educational documentation set)"
RETRY_STATUSES = {429, 500, 502, 503, 504}
HEADINGS = {f"h{number}" for number in range(1, 7)}
IGNORED_CLASSES = {
    "td-page-meta", "td-toc", "feedback--wrapper", "pageinfo",
    "editpage", "td-heading-self-link",
}


class PoliteSession:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.last_request = {}
        self.delay = {}
        self.robots = {}

    def get(self, url, **kwargs):
        origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
        for attempt in range(4):
            remaining = self.delay.get(origin, 1.0) - (
                time.monotonic() - self.last_request.get(origin, 0.0)
            )
            if remaining > 0:
                time.sleep(remaining)
            self.last_request[origin] = time.monotonic()
            try:
                response = self.session.get(url, timeout=20, **kwargs)
            except requests.RequestException:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
                continue
            if response.status_code not in RETRY_STATUSES or attempt == 3:
                return response
            retry_after = response.headers.get("Retry-After", "")
            wait = int(retry_after) if retry_after.isdigit() else 2 ** attempt
            time.sleep(min(wait, 30))
        raise RuntimeError("Request retry limit reached")

    def allowed(self, url):
        origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
        if origin not in self.robots:
            robots_response = self.get(origin + "/robots.txt", allow_redirects=True)
            if robots_response.status_code in {401, 403}:
                self.robots[origin] = None
            elif robots_response.status_code == 404:
                self.robots[origin] = RobotFileParser()
                self.robots[origin].parse([])
            else:
                robots_response.raise_for_status()
                policy = RobotFileParser()
                policy.parse(robots_response.text.splitlines())
                self.robots[origin] = policy
                self.delay[origin] = max(1.0, float(policy.crawl_delay(USER_AGENT) or 0))
        policy = self.robots[origin]
        return policy is not None and policy.can_fetch(USER_AGENT, url)

    def fetch_page(self, url, headers):
        current = url
        for _ in range(6):
            if not self.allowed(current):
                return None, current
            response = self.get(current, headers=headers, allow_redirects=False)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    raise RuntimeError(f"Redirect without Location: {current}")
                current = urljoin(current, location)
                continue
            return response, current
        raise RuntimeError(f"Too many redirects: {url}")


def compact_text(tag):
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


def section_id(heading):
    if heading.get("id"):
        return heading["id"]
    anchor = heading.find(id=True)
    if anchor:
        return anchor["id"]
    return ""


def clean_page(html, source_url):
    soup = BeautifulSoup(html, "html.parser")
    article = soup.select_one(".td-content") or soup.select_one("article") or soup.select_one("main")
    if article is None:
        raise ValueError(f"Documentation article was not found: {source_url}")

    for item in article.select("nav, footer, script, style, form, #pre-footer, .td-page-meta, .td-toc, .feedback--wrapper, .pageinfo, .editpage"):
        item.decompose()

    title_tag = article.find("h1")
    title = compact_text(title_tag) if title_tag else compact_text(soup.title) if soup.title else source_url
    blocks = []
    headings = {}

    def add_block(kind, text):
        if text:
            active = [headings[level] for level in sorted(headings)]
            current = active[-1] if active else {"title": title, "id": ""}
            blocks.append({
                "type": kind,
                "text": text,
                "heading": current["title"],
                "heading_id": current["id"],
                "heading_path": [heading["title"] for heading in active],
            })

    def walk(node):
        if not isinstance(node, Tag):
            return
        if node.name in {"nav", "footer", "script", "style", "form"}:
            return
        if IGNORED_CLASSES.intersection(node.get("class", [])):
            return
        if node.name in HEADINGS:
            level = int(node.name[1])
            for old_level in list(headings):
                if old_level >= level:
                    del headings[old_level]
            headings[level] = {"title": compact_text(node), "id": section_id(node)}
            add_block("heading", compact_text(node))
            return
        if node.name == "pre":
            # No whitespace normalization or stripping is allowed for code.
            add_block("code", node.get_text(separator="", strip=False))
            return
        if node.name == "table":
            rows = []
            for row in node.find_all("tr"):
                cells = row.find_all(["th", "td"], recursive=False)
                if cells:
                    rows.append("| " + " | ".join(compact_text(cell) for cell in cells) + " |")
            add_block("table", "\n".join(rows))
            return
        if node.name == "p":
            add_block("text", compact_text(node))
            return
        if node.name == "li":
            pieces = []
            for child in node.children:
                if isinstance(child, NavigableString):
                    pieces.append(str(child))
                elif isinstance(child, Tag) and child.name not in {"ul", "ol", "pre", "table", "div"}:
                    pieces.append(compact_text(child))
            line = re.sub(r"\s+", " ", " ".join(pieces)).strip()
            add_block("list", "- " + line if line else "")
            for child in node.children:
                if isinstance(child, Tag) and child.name in {"ul", "ol", "pre", "table", "div"}:
                    walk(child)
            return
        if node.name in {"dt", "dd"}:
            add_block("text", compact_text(node))
            return
        for child in node.children:
            if isinstance(child, Tag):
                walk(child)

    walk(article)
    if not blocks:
        raise ValueError(f"No documentation content was extracted: {source_url}")
    digest = hashlib.sha256(
        json.dumps(blocks, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {"url": source_url, "title": title, "content_hash": digest, "blocks": blocks}


def scrape(refresh=False):
    HTML_DIR.mkdir(parents=True, exist_ok=True)
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    manifest = read_json(SCRAPE_MANIFEST, {})
    urls = [canonical_url(line) for line in URLS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    unique_urls = list(dict.fromkeys(urls))
    print(f"URLs: {len(urls)} listed, {len(unique_urls)} unique")
    polite = PoliteSession()

    for url in unique_urls:
        key = short_hash(url)
        html_path = HTML_DIR / f"{key}.html"
        cleaned_path = CLEAN_DIR / f"{key}.json"
        previous = manifest.get(url, {})
        if not refresh and previous.get("status") == "ok" and html_path.exists() and cleaned_path.exists():
            # Re-clean cached HTML so scraper fixes apply without a new site request.
            cleaned = clean_page(html_path.read_bytes(), previous.get("source_url", url))
            if cleaned["content_hash"] != previous.get("content_hash"):
                write_json(cleaned_path, cleaned)
                previous["content_hash"] = cleaned["content_hash"]
                manifest[url] = previous
                write_json(SCRAPE_MANIFEST, manifest)
                print(f"RECLEANED {url}: {len(cleaned['blocks'])} blocks")
            else:
                print(f"CACHED {url}")
            continue
        if not refresh and previous.get("status") in {"not_found", "disallowed"}:
            print(f"SKIP {previous['status']} {url}")
            continue

        headers = {}
        if refresh and html_path.exists():
            if previous.get("etag"):
                headers["If-None-Match"] = previous["etag"]
            if previous.get("last_modified"):
                headers["If-Modified-Since"] = previous["last_modified"]
        try:
            response, final_url = polite.fetch_page(url, headers)
            if response is None:
                status = "disallowed"
                print(f"SKIP robots.txt {url}")
            elif response.status_code == 304 and html_path.exists():
                source_url = previous.get("source_url", url)
                cleaned = clean_page(html_path.read_bytes(), source_url)
                if not cleaned_path.exists() or cleaned["content_hash"] != previous.get("content_hash"):
                    write_json(cleaned_path, cleaned)
                    previous["content_hash"] = cleaned["content_hash"]
                    print(f"RECLEANED {url}: {len(cleaned['blocks'])} blocks")
                else:
                    print(f"UNCHANGED {url}")
                status = "ok"
            elif response.status_code == 404:
                status = "not_found"
                print(f"SKIP 404 {url}")
            else:
                response.raise_for_status()
                source_url = canonical_url(final_url)
                cleaned = clean_page(response.content, source_url)
                html_path.write_bytes(response.content)
                write_json(cleaned_path, cleaned)
                previous.update({
                    "source_url": source_url,
                    "etag": response.headers.get("ETag", ""),
                    "last_modified": response.headers.get("Last-Modified", ""),
                    "content_hash": cleaned["content_hash"],
                })
                status = "ok"
                print(f"SAVED {url}: {len(cleaned['blocks'])} blocks")
            previous["status"] = status
            previous["checked_at"] = datetime.now(timezone.utc).isoformat()
            manifest[url] = previous
            write_json(SCRAPE_MANIFEST, manifest)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            print(f"ERROR {url}: {exc}")
            # Keep an earlier good cached page if a refresh failed.
            if not (html_path.exists() and cleaned_path.exists()):
                manifest[url] = {"status": "error", "error": str(exc)}
                write_json(SCRAPE_MANIFEST, manifest)


def main():
    parser = argparse.ArgumentParser(description="Fetch and clean the fixed URL list")
    parser.add_argument("--refresh", action="store_true", help="Check cached pages for changes")
    args = parser.parse_args()
    scrape(refresh=args.refresh)


if __name__ == "__main__":
    main()
