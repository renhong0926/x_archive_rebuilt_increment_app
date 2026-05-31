#!/usr/bin/env python3
"""Archive URLs from a Twitter/X bookmarks JSON or HTML export as one file per URL."""

from __future__ import annotations

import argparse
import csv
import html
from html.parser import HTMLParser
import hashlib
import json
import re
import time
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


TWITTER_ASSIGNMENT_RE = re.compile(r"^\s*window\.YTD\.[^=]+=\s*", re.DOTALL)
URL_RE = re.compile(r"https?://[^\s\"'<>\\]+")


@dataclass(frozen=True)
class BookmarkURL:
    url: str
    source: str
    tweet_id: str | None = None


@dataclass
class TableCell:
    text: str
    links: list[str]


class HTMLTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[TableCell]]] = []
        self._current_table: list[list[TableCell]] | None = None
        self._current_row: list[TableCell] | None = None
        self._current_cell_text: list[str] | None = None
        self._current_cell_links: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag == "table":
            self._current_table = []
        elif tag == "tr" and self._current_table is not None:
            self._current_row = []
        elif tag in {"td", "th"} and self._current_row is not None:
            self._current_cell_text = []
            self._current_cell_links = []
        elif tag == "a" and self._current_cell_links is not None:
            href = attrs_dict.get("href")
            if href and href.startswith(("http://", "https://")):
                self._current_cell_links.append(html.unescape(href))

    def handle_data(self, data: str) -> None:
        if self._current_cell_text is not None:
            self._current_cell_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._current_row is not None:
            text = " ".join("".join(self._current_cell_text or []).split())
            self._current_row.append(TableCell(text=text, links=self._current_cell_links or []))
            self._current_cell_text = None
            self._current_cell_links = None
        elif tag == "tr" and self._current_table is not None and self._current_row is not None:
            if self._current_row:
                self._current_table.append(self._current_row)
            self._current_row = None
        elif tag == "table" and self._current_table is not None:
            self.tables.append(self._current_table)
            self._current_table = None


def load_twitter_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    text = TWITTER_ASSIGNMENT_RE.sub("", text).strip()
    if text.endswith(";"):
        text = text[:-1]
    return json.loads(text)


def iter_objects(value: Any) -> Any:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from iter_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from iter_objects(child)


def clean_url(url: str) -> str:
    return url.rstrip(".,);]")


def extract_urls(data: Any) -> list[BookmarkURL]:
    found: dict[str, BookmarkURL] = {}

    for obj in iter_objects(data):
        tweet_id = (
            obj.get("tweetId")
            or obj.get("tweet_id")
            or obj.get("id_str")
            or obj.get("rest_id")
        )

        # Twitter archive URL objects usually carry expanded_url.
        for key in ("expanded_url", "expandedUrl", "unwound_url", "url"):
            value = obj.get(key)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                url = clean_url(value)
                found.setdefault(url, BookmarkURL(url=url, source=key, tweet_id=tweet_id))

        # Some exports hide URLs inside full_text/text fields.
        for key in ("full_text", "text"):
            value = obj.get(key)
            if isinstance(value, str):
                for match in URL_RE.findall(value):
                    url = clean_url(match)
                    found.setdefault(url, BookmarkURL(url=url, source=key, tweet_id=tweet_id))

    return sorted(found.values(), key=lambda item: item.url)


def normalize_header(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def extract_urls_from_html(path: Path, column: str) -> list[BookmarkURL]:
    parser = HTMLTableParser()
    parser.feed(path.read_text(encoding="utf-8"))
    wanted_header = normalize_header(column)
    found: dict[str, BookmarkURL] = {}

    for table in parser.tables:
        if not table:
            continue

        header_row_index = None
        url_column_index = None
        for row_index, row in enumerate(table):
            headers = [normalize_header(cell.text) for cell in row]
            if wanted_header in headers:
                header_row_index = row_index
                url_column_index = headers.index(wanted_header)
                break

        if header_row_index is None or url_column_index is None:
            continue

        for row in table[header_row_index + 1 :]:
            if url_column_index >= len(row):
                continue
            cell = row[url_column_index]
            candidates = cell.links or URL_RE.findall(cell.text)
            for candidate in candidates:
                url = clean_url(candidate)
                found.setdefault(url, BookmarkURL(url=url, source=f"html:{column}"))

    return sorted(found.values(), key=lambda item: item.url)


def looks_like_html(path: Path) -> bool:
    suffix = path.suffix.casefold()
    if suffix in {".html", ".htm"}:
        return True
    sample = path.read_text(encoding="utf-8", errors="ignore")[:1000].casefold()
    return "<html" in sample or "<table" in sample


def load_bookmarks(path: Path, input_format: str, html_column: str) -> list[BookmarkURL]:
    if input_format == "html" or (input_format == "auto" and looks_like_html(path)):
        return extract_urls_from_html(path, html_column)
    return extract_urls(load_twitter_json(path))


def safe_filename(url: str, index: int, extension: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc.replace(":", "_") or "unknown-host"
    path = parsed.path.strip("/").replace("/", "-") or "index"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{host}-{path}").strip("-")
    slug = slug[:90] or "bookmark"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    return f"{index:05d}-{slug}-{digest}.{extension}"


def fetch_url(url: str, timeout: float) -> tuple[bytes, str, str]:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        body = response.read()
        final_url = response.geturl()
        content_type = response.headers.get_content_type() or "application/octet-stream"
        return body, final_url, content_type


def html_with_metadata(body: bytes, url: str, final_url: str, content_type: str) -> bytes:
    if content_type not in {"text/html", "application/xhtml+xml"}:
        return body

    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = body.decode("utf-8", errors="replace")

    metadata = (
        "\n<!--\n"
        f"Archived from: {url}\n"
        f"Final URL: {final_url}\n"
        f"Archived at: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n"
        "-->\n"
    )
    if "</head>" in text.lower():
        return (metadata + text).encode("utf-8")
    return (metadata + text).encode("utf-8")


def mhtml_document(body: bytes, url: str, final_url: str, content_type: str) -> bytes:
    message = EmailMessage()
    message["Subject"] = f"Archived bookmark: {url}"
    message["From"] = "bookmark-archiver"
    message["To"] = "local-archive"
    message["MIME-Version"] = "1.0"
    message.set_type("multipart/related")

    part = EmailMessage()
    part["Content-Location"] = final_url
    maintype, subtype = (content_type.split("/", 1) + ["octet-stream"])[:2]
    part.set_content(body, maintype=maintype, subtype=subtype)
    message.attach(part)
    return bytes(message)


def default_chrome_path() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def wait_for_tweet_or_page(page: Any, wait_ms: int) -> None:
    selectors = [
        "article[data-testid='tweet']",
        "[data-testid='tweetText']",
        "main",
        "article",
        "body",
    ]
    for selector in selectors:
        try:
            page.wait_for_selector(selector, timeout=wait_ms)
            return
        except Exception:
            continue


def capture_bookmarks(bookmarks: list[BookmarkURL], args: argparse.Namespace, output_dir: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "Screenshot/PDF capture requires Playwright.\n"
            "Install it with:\n"
            "  python3 -m pip install playwright\n"
            "  python3 -m playwright install chromium"
        ) from exc

    manifest = output_dir / "manifest.csv"
    completed = load_completed(manifest) if args.resume else set()
    extension = "pdf" if args.capture == "pdf" else "png"
    user_data_dir = Path(args.browser_profile).expanduser()
    user_data_dir.mkdir(parents=True, exist_ok=True)
    executable_path = args.browser_executable or default_chrome_path()

    with sync_playwright() as playwright:
        launch_options: dict[str, Any] = {
            "headless": args.headless,
            "viewport": {"width": args.viewport_width, "height": args.viewport_height},
        }
        if executable_path:
            launch_options["executable_path"] = executable_path

        context = playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            **launch_options,
        )
        page = context.new_page()

        for index, bookmark in enumerate(bookmarks, start=1):
            if bookmark.url in completed:
                print(f"[skip] {bookmark.url}")
                continue

            filename = safe_filename(bookmark.url, index, extension)
            destination = output_dir / filename
            print(f"[{index}/{len(bookmarks)}] capture {bookmark.url}")

            try:
                response = page.goto(
                    bookmark.url,
                    wait_until="domcontentloaded",
                    timeout=int(args.timeout * 1000),
                )
                page.wait_for_timeout(args.render_wait)
                wait_for_tweet_or_page(page, args.render_wait)
                final_url = page.url
                status_code = response.status if response else ""

                if args.capture == "pdf":
                    page.pdf(path=str(destination), format="Letter", print_background=True)
                    content_type = "application/pdf"
                else:
                    page.screenshot(
                        path=str(destination),
                        full_page=args.full_page,
                        animations="disabled",
                    )
                    content_type = "image/png"

                status = "ok"
                error = ""
            except Exception as exc:
                final_url = page.url
                content_type = ""
                status = "error"
                status_code = ""
                error = str(exc)

            write_manifest_row(
                manifest,
                {
                    "status": status,
                    "url": bookmark.url,
                    "final_url": final_url,
                    "file": str(destination if status == "ok" else ""),
                    "content_type": content_type,
                    "tweet_id": bookmark.tweet_id or "",
                    "error": f"{status_code} {error}".strip(),
                },
            )
            if args.delay:
                time.sleep(args.delay)

        context.close()


def write_manifest_row(manifest: Path, row: dict[str, str]) -> None:
    exists = manifest.exists()
    with manifest.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "status",
                "url",
                "final_url",
                "file",
                "content_type",
                "tweet_id",
                "error",
            ],
        )
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def load_completed(manifest: Path) -> set[str]:
    if not manifest.exists():
        return set()
    with manifest.open(newline="", encoding="utf-8") as handle:
        return {row["url"] for row in csv.DictReader(handle) if row.get("status") == "ok"}


def archive(args: argparse.Namespace) -> int:
    input_path = Path(args.input).expanduser()
    output_dir = Path(args.output).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = output_dir / "manifest.csv"

    bookmarks = load_bookmarks(input_path, args.input_format, args.html_column)
    if args.limit:
        bookmarks = bookmarks[: args.limit]

    if args.capture in {"screenshot", "pdf"}:
        print(f"Found {len(bookmarks)} unique URLs.")
        capture_bookmarks(bookmarks, args, output_dir)
        print(f"Manifest: {manifest}")
        return 0

    completed = load_completed(manifest) if args.resume else set()
    extension = "mhtml" if args.format == "mhtml" else "html"

    print(f"Found {len(bookmarks)} unique URLs.")
    for index, bookmark in enumerate(bookmarks, start=1):
        if bookmark.url in completed:
            print(f"[skip] {bookmark.url}")
            continue

        filename = safe_filename(bookmark.url, index, extension)
        destination = output_dir / filename
        print(f"[{index}/{len(bookmarks)}] {bookmark.url}")

        try:
            body, final_url, content_type = fetch_url(bookmark.url, args.timeout)
            if args.format == "mhtml":
                payload = mhtml_document(body, bookmark.url, final_url, content_type)
            else:
                payload = html_with_metadata(body, bookmark.url, final_url, content_type)
            destination.write_bytes(payload)
            status = "ok"
            error = ""
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            final_url = ""
            content_type = ""
            status = "error"
            error = str(exc)

        write_manifest_row(
            manifest,
            {
                "status": status,
                "url": bookmark.url,
                "final_url": final_url,
                "file": str(destination if status == "ok" else ""),
                "content_type": content_type,
                "tweet_id": bookmark.tweet_id or "",
                "error": error,
            },
        )
        if args.delay:
            time.sleep(args.delay)

    print(f"Manifest: {manifest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download URLs from a Twitter/X bookmarks JSON or HTML export."
    )
    parser.add_argument("input", help="Path to Twitter/X bookmarks JSON, JS, or HTML file")
    parser.add_argument(
        "--input-format",
        choices=("auto", "json", "html"),
        default="auto",
        help="Input parser to use. auto detects .html/.htm files.",
    )
    parser.add_argument(
        "--html-column",
        default="URL",
        help="Column header to read when input is an HTML table.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="bookmarks-archive",
        help="Directory for archived files and manifest.csv",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=("html", "mhtml"),
        default="html",
        help="Output format. mhtml wraps the fetched page body in an MHTML file.",
    )
    parser.add_argument(
        "--capture",
        choices=("download", "screenshot", "pdf"),
        default="download",
        help="Use browser capture instead of direct HTML/MHTML download.",
    )
    parser.add_argument(
        "--browser-profile",
        default="browser-profile",
        help="Browser profile directory for screenshot/PDF capture.",
    )
    parser.add_argument(
        "--browser-executable",
        help="Path to Chrome, Edge, or Chromium executable for screenshot/PDF capture.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser capture without a visible browser window.",
    )
    parser.add_argument("--viewport-width", type=int, default=1280, help="Browser viewport width")
    parser.add_argument("--viewport-height", type=int, default=1800, help="Browser viewport height")
    parser.add_argument(
        "--render-wait",
        type=int,
        default=5000,
        help="Milliseconds to wait after page load before capture.",
    )
    parser.add_argument(
        "--no-full-page",
        action="store_false",
        dest="full_page",
        help="Capture only the visible viewport instead of the full page.",
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="Request timeout in seconds")
    parser.add_argument("--delay", type=float, default=1.0, help="Delay between downloads")
    parser.add_argument("--limit", type=int, help="Only process the first N URLs")
    parser.add_argument(
        "--no-resume",
        action="store_false",
        dest="resume",
        help="Download URLs again even if manifest.csv already marks them ok",
    )
    parser.set_defaults(resume=True, full_page=True)
    return archive(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
