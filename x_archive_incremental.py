#!/usr/bin/env python3
"""Incrementally add new twitter-web-exporter records to an existing archive.

This script is for the common follow-up workflow:

1. Run twitter-web-exporter again and get a new JSON/CSV export plus new media.
2. Keep the existing rebuilt archive folder.
3. Add only records that are not already in archive-data.json.

It generates missing records/*.html files and refreshes archive-data.json plus
assets/archive-data.js so the existing index.html can discover the new records.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from x_archive_builder import (
    build_css,
    build_index_js,
    build_index_page,
    build_record_page,
    load_records,
    record_filename,
    resolve_media,
)


def load_existing_index(archive_dir: Path) -> list[dict]:
    """Load the archive's existing index data, or return an empty list."""

    index_path = archive_dir / "archive-data.json"
    if not index_path.exists():
        return []
    data = json.loads(index_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{index_path} must contain a list of records.")
    return data


def write_index_files(archive_dir: Path, index_data: list[dict]) -> None:
    """Write both JSON and JavaScript versions of the searchable index data."""

    assets_dir = archive_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    archive_json = json.dumps(index_data, ensure_ascii=False, separators=(",", ":"))
    (archive_dir / "archive-data.json").write_text(archive_json, encoding="utf-8")
    (assets_dir / "archive-data.js").write_text(
        f"window.ARCHIVE_DATA={archive_json};\n",
        encoding="utf-8",
    )


def ensure_archive_shell(archive_dir: Path) -> None:
    """Create/refresh static shell files needed by index.html.

    Existing archives already have these files. Refreshing them keeps old
    archives compatible with newer index features such as pagination controls.
    """

    assets_dir = archive_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (archive_dir / "index.html").write_text(build_index_page(), encoding="utf-8")
    (assets_dir / "archive.css").write_text(build_css(), encoding="utf-8")
    (assets_dir / "index.js").write_text(build_index_js(), encoding="utf-8")


def index_entry_for_record(
    record: dict,
    filename: str,
    media_items: list,
    archive_dir: Path,
    media_dir: Path,
) -> dict:
    """Create the compact record object consumed by index.js."""

    return {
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
                    os.path.relpath(media_dir / item.local_name, archive_dir)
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


def update_archive(
    source: Path,
    media_dir: Path,
    archive_dir: Path,
    limit: int | None,
    replace: bool,
    backup: bool,
) -> tuple[int, int]:
    """Add new source records to an existing generated archive.

    Returns:
        A tuple of (added_count, skipped_count).
    """

    records = load_records(source)
    if limit:
        records = records[:limit]

    records_dir = archive_dir / "records"
    records_dir.mkdir(parents=True, exist_ok=True)
    ensure_archive_shell(archive_dir)

    index_data = load_existing_index(archive_dir)
    existing_positions = {str(item.get("id") or ""): pos for pos, item in enumerate(index_data)}

    added = 0
    skipped = 0
    for record in records:
        record_id = str(record.get("id") or "")
        if not record_id:
            skipped += 1
            continue
        if record_id in existing_positions and not replace:
            skipped += 1
            continue

        media_items = [
            resolve_media(item, media_dir, records_dir)
            for item in (record.get("media") or [])
        ]
        filename = record_filename(record)
        record_path = records_dir / filename
        record_path.write_text(build_record_page(record, media_items, ".."), encoding="utf-8")

        entry = index_entry_for_record(record, filename, media_items, archive_dir, media_dir)
        if record_id in existing_positions:
            index_data[existing_positions[record_id]] = entry
        else:
            existing_positions[record_id] = len(index_data)
            index_data.append(entry)
            added += 1

    if backup and (archive_dir / "archive-data.json").exists():
        shutil.copy2(
            archive_dir / "archive-data.json",
            archive_dir / "archive-data.json.bak-before-incremental",
        )
    write_index_files(archive_dir, index_data)
    return added, skipped


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Add new JSON/CSV bookmark records to an existing rebuilt archive."
    )
    parser.add_argument("--source", required=True, help="New JSON or CSV export file.")
    parser.add_argument("--media-dir", required=True, help="Folder containing existing/new media.")
    parser.add_argument("--archive-dir", required=True, help="Existing rebuilt_archive folder.")
    parser.add_argument("--limit", type=int, help="Process only the first N source records.")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Regenerate records already present in the archive instead of skipping them.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Do not create archive-data.json.bak-before-incremental before updating.",
    )
    args = parser.parse_args()

    added, skipped = update_archive(
        Path(args.source).expanduser(),
        Path(args.media_dir).expanduser(),
        Path(args.archive_dir).expanduser(),
        args.limit,
        args.replace,
        not args.no_backup,
    )
    print(f"Added {added} records; skipped {skipped} records.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
