"""
Newsletter Curator - Main Orchestrator
Runs the full 5-layer pipeline:
  1. Load config (sources + recipients)
  2. Fetch latest unsent stories from all newsletters (Layer 2)
  3. Curate impactful stories with Groq AI (Layer 3)
  4. Build HTML email digest (Layer 4)
  5. Send email to all recipients (Layer 5)
"""

import json
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).parent.resolve()

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from builder import build
from curator import curate
from deduplicator import semantic_dedupe
from fetcher import dedupe_stories, fetch_all, normalize_url, save_sent_stories, story_fingerprint
from sender import send


def _finalize_digest(digest):
    """Apply deterministic dedupe after AI curation and split sections cleanly."""
    main_stories = digest.get("stories", [])
    media_stories = digest.get("media_startups", [])

    unique_main = dedupe_stories(main_stories, include_seen=True)
    used_urls = {normalize_url(story.get("url", "")) for story in unique_main}
    used_titles = {story_fingerprint(story) for story in unique_main}
    unique_media = [
        story
        for story in dedupe_stories(media_stories, include_seen=True)
        if normalize_url(story.get("url", "")) not in used_urls
        and story_fingerprint(story) not in used_titles
    ]

    digest["stories"] = unique_main
    digest["media_startups"] = unique_media
    return digest


def _all_digest_stories(digest):
    return digest.get("stories", []) + digest.get("media_startups", [])


def main():
    print("=" * 50)
    print("  Newsletter Curator starting")
    print("=" * 50)
    print()

    sources_path = _SCRIPT_DIR / "config" / "sources.json"
    recipients_path = _SCRIPT_DIR / "config" / "recipients.json"

    if not sources_path.exists():
        print("ERROR: config/sources.json not found")
        sys.exit(1)
    if not recipients_path.exists():
        print("ERROR: config/recipients.json not found")
        sys.exit(1)

    sources = json.loads(sources_path.read_text(encoding="utf-8"))["sources"]
    recipients = json.loads(recipients_path.read_text(encoding="utf-8"))

    if not isinstance(recipients, list) or not recipients:
        print("ERROR: config/recipients.json must contain at least one email address")
        sys.exit(1)

    print(f"Sources: {len(sources)} newsletters")
    print(f"Recipients: {len(recipients)} subscribers")
    print()

    stories = fetch_all(sources)
    if not stories:
        print("\nNo new stories found. Skipping this run.")
        return

    stories = semantic_dedupe(stories)
    if not stories:
        print("\nNo stories survived deduplication. Skipping this run.")
        return
    print()

    digest = _finalize_digest(curate(stories))
    if not _all_digest_stories(digest):
        print("\nAI did not select any publishable stories. Skipping this run.")
        return
    print()

    html = build(digest)
    print()

    delivered = send(digest["subject"], html, recipients)
    if delivered:
        save_sent_stories(_all_digest_stories(digest))
    else:
        print("Preview-only delivery mode: sent-story caches were not updated.")

    print()
    print("=" * 50)
    print("  Done")
    print("=" * 50)


if __name__ == "__main__":
    main()
