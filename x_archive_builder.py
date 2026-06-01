#!/usr/bin/env python3
"""Build a searchable local X/Twitter bookmark archive.

This module consumes JSON or CSV files exported by prinsss/twitter-web-exporter
and turns them into a static local website:

* index.html for search, filtering, pagination, and media previews
* records/<tweet-id>.html for one standalone page per tweet
* assets/archive-data.js so the index can work from file:// without a server

The exporter is responsible for collecting live X/Twitter data and downloading
media. This builder only reorganizes already-local records and media.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


IMAGE_EXTENSIONS = {
    "jpg": ".jpg",
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "gif": ".gif",
}


@dataclass(frozen=True)
class LocalMedia:
    """Resolved media metadata for one image/video attached to a tweet.

    local_path is relative to an individual record page. The index page receives
    a separate index_path later because it lives one directory higher.
    """

    kind: str
    original_url: str
    local_path: str | None
    local_name: str | None
    missing: bool


def slug(value: str, fallback: str = "record") -> str:
    """Return a filesystem-safe short slug for a screen name or fallback label."""

    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-")
    return cleaned[:90] or fallback


def media_key_from_url(url: str) -> str | None:
    """Extract the filename-like final path component from a media URL."""

    parsed = urlparse(url)
    filename = Path(parsed.path).name
    if not filename:
        return None
    return filename


def image_media_candidates(url: str) -> list[str]:
    """Return possible local filenames for a pbs.twimg.com image URL.

    twitter-web-exporter often downloads photos without an extension, using the
    media ID as the filename. Some tools may preserve an extension, so this
    function tries both forms:

    * HJl7MeBWMAc1RBq
    * HJl7MeBWMAc1RBq.jpg
    """

    parsed = urlparse(url)
    key = Path(parsed.path).name
    candidates = [key] if key else []

    # X image URLs carry the real image format in the query string, not in the
    # path. Example: /media/HJl7...?format=jpg&name=orig.
    query_parts = dict(
        part.split("=", 1) for part in parsed.query.split("&") if "=" in part
    )
    fmt = query_parts.get("format", "").lower()
    if key and fmt in IMAGE_EXTENSIONS:
        candidates.append(f"{key}{IMAGE_EXTENSIONS[fmt]}")
    return candidates


def video_media_candidates(url: str) -> list[str]:
    """Return possible local filenames for a video URL.

    Video URLs usually end with the final .mp4 filename before the query string.
    """

    key = media_key_from_url(url)
    return [key] if key else []


def resolve_media(media: dict, media_dir: Path, from_dir: Path) -> LocalMedia:
    """Match one exported media object to a file in the local media directory.

    The exported record includes remote URLs. The already-downloaded local media
    folder includes filenames derived from those URLs. We try the expected local
    names and return a missing marker if none exists, rather than failing the
    whole archive build.
    """

    kind = str(media.get("type") or "unknown")
    original = str(media.get("original") or media.get("thumbnail") or media.get("url") or "")
    candidates = video_media_candidates(original) if kind == "video" else image_media_candidates(original)

    for candidate in candidates:
        media_path = media_dir / candidate
        if candidate and media_path.exists():
            return LocalMedia(
                kind=kind,
                original_url=original,
                # Store paths relative to records/*.html so generated archives
                # can be moved as long as X_media stays in the same relative
                # location.
                local_path=os.path.relpath(media_path, from_dir),
                local_name=candidate,
                missing=False,
            )

    return LocalMedia(
        kind=kind,
        original_url=original,
        local_path=None,
        local_name=candidates[0] if candidates else None,
        missing=True,
    )


def format_count(value: object) -> str:
    """Format engagement counts with thousands separators."""

    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def text_to_html(value: str) -> str:
    """Escape tweet text and turn visible URLs into clickable links."""

    escaped = html.escape(value or "")
    url_re = re.compile(r"(https?://[^\s<]+)")
    linked = url_re.sub(r'<a href="\1">\1</a>', escaped)
    return linked.replace("\n", "<br>")


def record_filename(record: dict) -> str:
    """Create a stable per-tweet HTML filename."""

    tweet_id = str(record.get("id") or "unknown")
    screen_name = str(record.get("screen_name") or "unknown")
    return f"{tweet_id}-{slug(screen_name)}.html"


def build_record_page(record: dict, media_items: list[LocalMedia], rel_to_root: str) -> str:
    """Render the standalone HTML page for a single tweet record."""

    title = f"{record.get('name') or record.get('screen_name') or 'Tweet'} - {record.get('id')}"
    screen_name = html.escape(str(record.get("screen_name") or ""))
    profile_name = html.escape(str(record.get("name") or ""))
    created_at = html.escape(str(record.get("created_at") or ""))
    tweet_url = html.escape(str(record.get("url") or ""))
    full_text = text_to_html(str(record.get("full_text") or ""))

    media_html = []
    for item in media_items:
        # Videos are embedded with native browser controls. Images link to their
        # source file so users can open/download the full-resolution media.
        if item.local_path and item.kind == "video":
            media_html.append(
                f'<figure class="media-item"><video controls preload="metadata" src="{html.escape(item.local_path)}"></video>'
                f'<figcaption>{html.escape(item.local_name or "")}</figcaption></figure>'
            )
        elif item.local_path:
            media_html.append(
                f'<figure class="media-item"><a href="{html.escape(item.local_path)}">'
                f'<img src="{html.escape(item.local_path)}" alt=""></a>'
                f'<figcaption>{html.escape(item.local_name or "")}</figcaption></figure>'
            )
        else:
            # Missing media should be visible in the archive rather than silently
            # disappearing; this makes incomplete exports auditable.
            media_html.append(
                f'<div class="missing-media">Missing {html.escape(item.kind)}: '
                f'{html.escape(item.original_url)}</div>'
            )

    metrics = [
        ("Favorites", "favorite_count"),
        ("Retweets", "retweet_count"),
        ("Bookmarks", "bookmark_count"),
        ("Quotes", "quote_count"),
        ("Replies", "reply_count"),
        ("Views", "views_count"),
    ]
    metric_html = "\n".join(
        f'<span><strong>{format_count(record.get(key))}</strong>{label}</span>'
        for label, key in metrics
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <link rel="stylesheet" href="{rel_to_root}/assets/archive.css">
</head>
<body>
  <header class="record-top">
    <a href="{rel_to_root}/index.html">Back to index</a>
    <a href="{tweet_url}">Open original</a>
  </header>
  <main class="record-page">
    <article class="tweet-card">
      <section class="tweet-head">
        <div class="avatar">{html.escape((profile_name or screen_name or '?')[:1])}</div>
        <div>
          <h1>{profile_name}</h1>
          <p>@{screen_name} · {created_at}</p>
        </div>
      </section>
      <section class="tweet-text">{full_text}</section>
      <section class="media-grid">{''.join(media_html)}</section>
      <section class="metrics">{metric_html}</section>
      <section class="details">
        <p><strong>Tweet ID:</strong> {html.escape(str(record.get("id") or ""))}</p>
        <p><strong>URL:</strong> <a href="{tweet_url}">{tweet_url}</a></p>
      </section>
    </article>
  </main>
</body>
</html>
"""


def build_index_page() -> str:
    """Return the static index shell.

    Data and behavior are loaded from generated files under assets/. Keeping the
    shell small makes it easier to modify the search UI independently from the
    record-generation code.
    """

    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>X Bookmark Archive</title>
  <link rel="stylesheet" href="assets/archive.css">
</head>
<body>
  <header class="index-top">
    <div>
      <h1>X Bookmark Archive</h1>
      <p id="summary">Loading records...</p>
    </div>
    <input id="search" type="search" placeholder="Search text, author, date, URL, media filename">
  </header>
  <main class="index-layout">
    <aside>
      <button data-filter="all">All</button>
      <button data-filter="video">With video</button>
      <button data-filter="photo">With images</button>
      <button data-filter="missing">Missing media</button>
      <label class="page-size-label" for="pageSize">Records per page</label>
      <select id="pageSize">
        <option value="50">50</option>
        <option value="100" selected>100</option>
        <option value="200">200</option>
        <option value="500">500</option>
      </select>
    </aside>
    <section>
      <nav class="pager" aria-label="Pagination">
        <button id="prevPage">Previous</button>
        <span id="pageInfo"></span>
        <label for="pageJump">Go to</label>
        <input id="pageJump" type="number" min="1" value="1">
        <button id="nextPage">Next</button>
      </nav>
      <section id="results" class="results"></section>
      <nav class="pager" aria-label="Pagination">
        <button id="prevPageBottom">Previous</button>
        <span id="pageInfoBottom"></span>
        <label for="pageJumpBottom">Go to</label>
        <input id="pageJumpBottom" type="number" min="1" value="1">
        <button id="nextPageBottom">Next</button>
      </nav>
    </section>
  </main>
  <script src="assets/archive-data.js"></script>
  <script src="assets/index.js"></script>
</body>
</html>
"""


def build_css() -> str:
    """Return CSS shared by the index and every tweet record page."""

    # The CSS is emitted as one string so the generated archive is self-contained
    # and does not depend on package data files at runtime.
    return """*{box-sizing:border-box}body{margin:0;background:#f6f7f8;color:#17202a;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:#0f8fd8;text-decoration:none}.index-top{position:sticky;top:0;z-index:2;display:grid;grid-template-columns:300px 1fr;gap:20px;align-items:center;padding:16px 22px;border-bottom:1px solid #d8dee4;background:rgba(255,255,255,.95);backdrop-filter:blur(12px)}.index-top h1{margin:0;font-size:20px}.index-top p{margin:3px 0 0;color:#536471;font-size:13px}#search{width:100%;padding:11px 12px;border:1px solid #d8dee4;border-radius:7px;font:inherit}.index-layout{display:grid;grid-template-columns:220px minmax(0,1fr);gap:20px;max-width:1220px;margin:0 auto;padding:20px 22px}aside{align-self:start;position:sticky;top:86px;display:grid;gap:8px}aside button,aside select,.pager button,.pager input{border:1px solid #d8dee4;background:#fff;border-radius:7px;padding:10px 12px;text-align:left;font:inherit}aside button,.pager button{cursor:pointer}aside button.active{border-color:#0f8fd8;background:#eef7fd}.page-size-label{margin-top:12px;color:#536471;font-size:13px}.pager{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin:0 0 12px}.pager:last-child{margin:12px 0 0}.pager button:disabled{opacity:.45;cursor:not-allowed}.pager span,.pager label{color:#536471;font-size:13px}.pager input{width:82px}.result,.tweet-card{background:#fff;border:1px solid #d8dee4;border-radius:8px}.result{display:grid;grid-template-columns:minmax(0,1fr) 150px auto;gap:14px;padding:14px 16px;margin-bottom:12px;align-items:start}.result h2{margin:0 0 4px;font-size:16px}.result p{margin:0 0 8px}.muted,.result-meta{color:#536471;font-size:13px}.badges{display:flex;flex-wrap:wrap;gap:7px}.badge{padding:2px 7px;border-radius:999px;background:#eef7fd;color:#246}.preview{position:relative;display:block;width:150px;aspect-ratio:16/10;border:1px solid #d8dee4;border-radius:7px;overflow:hidden;background:#111827}.preview img,.preview video{display:block;width:100%;height:100%;object-fit:cover}.preview span{position:absolute;left:6px;bottom:6px;padding:2px 7px;border-radius:999px;background:rgba(0,0,0,.68);color:#fff;font-size:12px}.original{white-space:nowrap}.record-top{display:flex;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid #d8dee4;background:#fff}.record-page{max-width:900px;margin:0 auto;padding:22px}.tweet-card{overflow:hidden}.tweet-head{display:grid;grid-template-columns:52px 1fr;gap:12px;padding:18px 20px 8px}.avatar{width:52px;height:52px;border-radius:50%;display:grid;place-items:center;background:#17202a;color:#fff;font-size:24px;font-weight:700}.tweet-head h1{margin:0;font-size:19px}.tweet-head p{margin:3px 0 0;color:#536471}.tweet-text{padding:8px 20px 16px 84px;font-size:18px;white-space:normal}.media-grid{display:grid;gap:12px;padding:0 20px 16px 84px}.media-item{margin:0;border:1px solid #d8dee4;border-radius:8px;overflow:hidden;background:#111827}.media-item img,.media-item video{display:block;width:100%;max-height:720px;object-fit:contain;background:#111827}.media-item figcaption{padding:8px 10px;color:#cbd5e1;font-size:12px}.missing-media{border:1px dashed #d8a31a;background:#fff8db;border-radius:7px;padding:10px;overflow-wrap:anywhere}.metrics{display:flex;flex-wrap:wrap;gap:14px;padding:12px 20px 12px 84px;border-top:1px solid #d8dee4;color:#536471}.metrics span{display:inline-flex;gap:4px}.metrics strong{color:#17202a}.details{padding:12px 20px 18px 84px;border-top:1px solid #d8dee4;color:#536471;font-size:13px;overflow-wrap:anywhere}.details p{margin:4px 0}@media(max-width:760px){.index-top,.index-layout{grid-template-columns:1fr}.index-layout{padding:14px}.record-page{padding:12px}.tweet-text,.media-grid,.metrics,.details{padding-left:20px}.result{grid-template-columns:1fr}.preview{width:100%;max-width:260px}aside{position:static}.pager{justify-content:space-between;flex-wrap:wrap}}"""


def build_index_js() -> str:
    """Return JavaScript for client-side search, filtering, and pagination."""

    # The JS reads window.ARCHIVE_DATA from archive-data.js. That avoids
    # file:// CORS restrictions that many browsers apply to fetch().
    return """let records=window.ARCHIVE_DATA||[];let active='all';let page=1;let totalPages=1;const results=document.getElementById('results');const search=document.getElementById('search');const summary=document.getElementById('summary');const pageSize=document.getElementById('pageSize');const prev=document.getElementById('prevPage');const next=document.getElementById('nextPage');const prevBottom=document.getElementById('prevPageBottom');const nextBottom=document.getElementById('nextPageBottom');const pageInfo=document.getElementById('pageInfo');const pageInfoBottom=document.getElementById('pageInfoBottom');const pageJump=document.getElementById('pageJump');const pageJumpBottom=document.getElementById('pageJumpBottom');function matches(r,q){const hay=[r.text,r.screen_name,r.name,r.created_at,r.url,(r.media||[]).map(m=>m.local_name).join(' ')].join(' ').toLowerCase();return hay.includes(q)}function passesFilter(r){if(active==='all')return true;if(active==='video')return r.media.some(m=>m.kind==='video'&&!m.missing);if(active==='photo')return r.media.some(m=>m.kind!=='video'&&!m.missing);if(active==='missing')return r.media.some(m=>m.missing);return true}function preview(r){const m=(r.media||[]).find(x=>!x.missing&&x.index_path);if(!m)return '';if(m.kind==='video')return `<a class="preview" href="${r.file}"><video muted preload="metadata" src="${m.index_path}"></video><span>video</span></a>`;return `<a class="preview" href="${r.file}"><img src="${m.index_path}" alt=""><span>${escapeHtml(m.kind)}</span></a>`}function render(){const q=search.value.trim().toLowerCase();const filtered=records.filter(r=>passesFilter(r)&&matches(r,q));const size=parseInt(pageSize.value,10)||100;totalPages=Math.max(1,Math.ceil(filtered.length/size));page=Math.min(Math.max(1,page),totalPages);const start=(page-1)*size;const pageRecords=filtered.slice(start,start+size);const showingStart=filtered.length?start+1:0;const showingEnd=Math.min(start+size,filtered.length);summary.textContent=`${records.length.toLocaleString()} records · ${filtered.length.toLocaleString()} matched · showing ${showingStart.toLocaleString()}-${showingEnd.toLocaleString()}`;const info=`Page ${page.toLocaleString()} of ${totalPages.toLocaleString()}`;pageInfo.textContent=info;pageInfoBottom.textContent=info;pageJump.max=pageJumpBottom.max=String(totalPages);pageJump.value=pageJumpBottom.value=String(page);prev.disabled=prevBottom.disabled=page<=1;next.disabled=nextBottom.disabled=page>=totalPages;results.innerHTML=pageRecords.map(r=>`<article class="result"><div><h2><a href="${r.file}">${escapeHtml(r.name||r.screen_name||r.id)}</a></h2><div class="result-meta">@${escapeHtml(r.screen_name||'')} · ${escapeHtml(r.created_at||'')} · ${escapeHtml(r.id)}</div><p>${escapeHtml(r.text||'').slice(0,420)}</p><div class="badges">${r.media.map(m=>`<span class="badge">${escapeHtml(m.kind)}${m.missing?' missing':''}</span>`).join('')}</div></div>${preview(r)}<a class="original" href="${r.url}">Original</a></article>`).join('')}function escapeHtml(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',\"'\":'&#39;'}[c]))}function resetAndRender(){page=1;render()}function goToPage(value){const target=parseInt(value,10);if(!Number.isFinite(target))return;page=Math.min(Math.max(1,target),totalPages);render();window.scrollTo({top:0,behavior:'smooth'})}document.querySelectorAll('aside button').forEach(btn=>btn.addEventListener('click',()=>{active=btn.dataset.filter;document.querySelectorAll('aside button').forEach(b=>b.classList.toggle('active',b===btn));resetAndRender()}));search.addEventListener('input',resetAndRender);pageSize.addEventListener('change',resetAndRender);[prev,prevBottom].forEach(btn=>btn.addEventListener('click',()=>{page--;render();window.scrollTo({top:0,behavior:'smooth'})}));[next,nextBottom].forEach(btn=>btn.addEventListener('click',()=>{page++;render();window.scrollTo({top:0,behavior:'smooth'})}));[pageJump,pageJumpBottom].forEach(input=>{input.addEventListener('change',()=>goToPage(input.value));input.addEventListener('keydown',event=>{if(event.key==='Enter')goToPage(input.value)})});document.querySelector('aside button').classList.add('active');render();"""


def build_archive(source: Path, media_dir: Path, output_dir: Path, limit: int | None) -> None:
    """Build the complete static archive into output_dir."""

    records = load_records(source)
    if limit:
        records = records[:limit]

    # The output is intentionally static: users can open index.html directly
    # from Finder/Explorer without running a local web server.
    records_dir = output_dir / "records"
    assets_dir = output_dir / "assets"
    records_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    (assets_dir / "archive.css").write_text(build_css(), encoding="utf-8")
    (assets_dir / "index.js").write_text(build_index_js(), encoding="utf-8")
    (output_dir / "index.html").write_text(build_index_page(), encoding="utf-8")

    index_data = []
    for record in records:
        # Resolve media once for the record page. The index data below receives
        # an additional index_path because index.html lives at a different depth
        # than records/*.html.
        media_items = [
            resolve_media(item, media_dir, records_dir)
            for item in (record.get("media") or [])
        ]
        filename = record_filename(record)
        (records_dir / filename).write_text(
            build_record_page(record, media_items, ".."),
            encoding="utf-8",
        )
        index_data.append(
            {
                "id": str(record.get("id") or ""),
                "created_at": record.get("created_at") or "",
                "text": record.get("full_text") or "",
                "screen_name": record.get("screen_name") or "",
                "name": record.get("name") or "",
                "url": record.get("url") or "",
                "file": f"records/{filename}",
                "media": [
                    {
                        **item.__dict__,
                        "index_path": (
                            # Path from index.html to the same local media file.
                            os.path.relpath(media_dir / item.local_name, output_dir)
                            if item.local_name and not item.missing
                            else None
                        ),
                    }
                    for item in media_items
                ],
                "favorite_count": record.get("favorite_count") or 0,
                "retweet_count": record.get("retweet_count") or 0,
                "bookmark_count": record.get("bookmark_count") or 0,
                "reply_count": record.get("reply_count") or 0,
                "views_count": record.get("views_count") or 0,
            }
        )

    archive_json = json.dumps(index_data, ensure_ascii=False, separators=(",", ":"))
    (output_dir / "archive-data.json").write_text(archive_json, encoding="utf-8")
    # Also write the same data as JavaScript so opening index.html over file://
    # still works in browsers that block local JSON fetches.
    (assets_dir / "archive-data.js").write_text(
        f"window.ARCHIVE_DATA={archive_json};\n",
        encoding="utf-8",
    )
    print(f"Built {len(index_data)} records in {output_dir}")


def parse_json_field(value: str) -> object:
    """Parse a CSV cell that may contain JSON, returning raw text on failure."""

    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def load_records(source: Path) -> list[dict]:
    """Load tweet records from a twitter-web-exporter JSON or CSV file."""

    suffix = source.suffix.lower()
    if suffix == ".json":
        records = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            raise ValueError("JSON source must contain a list of tweet records.")
        return records

    if suffix == ".csv":
        with source.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            records = []
            for row in reader:
                record = dict(row)
                # CSV exports serialize nested structures as JSON strings. Turn
                # them back into Python objects so the rest of the builder can
                # use the same code path as JSON exports.
                for key in ("media", "quoted_status", "retweeted_status", "metadata", "media_tags"):
                    parsed = parse_json_field(str(record.get(key) or ""))
                    record[key] = parsed if parsed is not None else ([] if key in {"media", "media_tags"} else None)
                # Numeric columns arrive as strings from CSV. Normalize them so
                # record pages and future consumers do not need CSV-specific
                # handling.
                for key in (
                    "favorite_count",
                    "retweet_count",
                    "bookmark_count",
                    "quote_count",
                    "reply_count",
                    "views_count",
                ):
                    try:
                        record[key] = int(record.get(key) or 0)
                    except ValueError:
                        record[key] = 0
                records.append(record)
            return records

    raise ValueError("Use the JSON or CSV export from twitter-web-exporter as the source file.")


def main() -> int:
    """Command-line entry point."""

    parser = argparse.ArgumentParser(description="Build a searchable X bookmark archive.")
    parser.add_argument(
        "--source",
        default="/Users/renhongwu/X_archive/twitter-Bookmarks-1780176973447.json",
        help="Path to exported JSON records.",
    )
    parser.add_argument(
        "--media-dir",
        default="/Users/renhongwu/X_archive/X_media",
        help="Path to local media folder.",
    )
    parser.add_argument(
        "--output",
        default="/Users/renhongwu/X_archive/rebuilt_archive",
        help="Output folder for generated archive site.",
    )
    parser.add_argument("--limit", type=int, help="Build only the first N records.")
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete existing output folder before rebuilding.",
    )
    args = parser.parse_args()

    output_dir = Path(args.output).expanduser()
    if args.clean and output_dir.exists():
        shutil.rmtree(output_dir)
    build_archive(
        Path(args.source).expanduser(),
        Path(args.media_dir).expanduser(),
        output_dir,
        args.limit,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
