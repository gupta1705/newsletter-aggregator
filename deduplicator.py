"""
Semantic Deduplicator (Issue 2)
Uses Groq AI to detect topic-level duplicate stories across different sources,
even when headlines are completely different.

Two-pass approach:
  Pass 1: Within-batch dedup (batches of ~25 stories)
  Pass 2: Cross-batch title reconciliation

Uses llama-3.1-8b-instant — fast, cheap, and well within Groq free-tier limits.
Typical run: ~5 API calls total (4 batches + 1 cross-batch).
"""

import json
import os
import time

import requests

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEDUP_MODEL = "llama-3.1-8b-instant"
BATCH_SIZE = 25
MAX_RETRIES = 3
RETRY_DELAY_BASE = 5


# ---------------------------------------------------------------------------
# Groq API helper
# ---------------------------------------------------------------------------

def _call_groq(prompt, api_key):
    """Make a single Groq API call with retry logic. Returns parsed JSON or None."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            payload = {
                "model": DEDUP_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": "You are a helpful assistant that responds only in valid JSON.",
                    },
                    {
                        "role": "user",
                        "content": prompt,
                    },
                ],
                "temperature": 0.1,
                "max_tokens": 2048,
                # Native JSON mode — prevents conversational preamble breaking json.loads()
                "response_format": {"type": "json_object"},
            }

            response = requests.post(
                GROQ_API_URL,
                headers=headers,
                json=payload,
                timeout=30,
            )

            if response.status_code == 200:
                text = response.json()["choices"][0]["message"]["content"].strip()
                return _parse_json(text)

            if response.status_code == 429:
                wait = RETRY_DELAY_BASE * attempt
                if attempt < MAX_RETRIES:
                    print(f"    Dedup rate limited. Waiting {wait}s...")
                    time.sleep(wait)
                    continue
                else:
                    print(f"    Dedup rate limited after {MAX_RETRIES} retries. Skipping this batch.")
                    return None

            print(f"    Dedup API error {response.status_code}: {response.text[:200]}")
            return None

        except requests.exceptions.RequestException as e:
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_BASE * attempt)
                continue
            print(f"    Dedup network error: {e}")
            return None

    return None


def _parse_json(text):
    """Parse JSON from Groq response, handling markdown fences."""
    if text.startswith("```"):
        lines = text.split("\n")
        end = len(lines) - 1 if lines[-1].strip() == "```" else len(lines)
        text = "\n".join(lines[1:end]).strip()
        if text.startswith("json"):
            text = text[4:].strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start_idx = text.find("{")
        end_idx = text.rfind("}") + 1
        if start_idx != -1 and end_idx > start_idx:
            try:
                return json.loads(text[start_idx:end_idx])
            except json.JSONDecodeError:
                pass
    return None


# ---------------------------------------------------------------------------
# Pass 1 — Within-batch dedup
# ---------------------------------------------------------------------------

def _dedup_batch(batch, batch_idx, api_key):
    """
    Send a batch of stories to Groq and ask it to identify topic-level
    duplicates. Returns a list of 0-indexed indices to keep.
    """
    stories_text = "\n".join(
        f"[{i+1}] {s['source']}: {s['title']}"
        + (f" — {s['summary'][:150]}" if s.get("summary") else "")
        for i, s in enumerate(batch)
    )

    prompt = f"""You are a duplicate news story detector. Below are {len(batch)} stories.

Group stories that cover the SAME event, announcement, or topic, even if they have completely different headlines or come from different sources.

For each group of duplicates, pick the single best version (most informative title and summary, most authoritative source).

Stories that are unique (no duplicates) must ALSO appear in unique_indices.

Return ONLY valid JSON:
{{
  "unique_indices": [1, 3, 5],
  "duplicate_groups": [
    {{"kept": 1, "dropped": [2], "reason": "Both cover same funding round"}}
  ]
}}

STORIES:
{stories_text}"""

    result = _call_groq(prompt, api_key)
    if not result or "unique_indices" not in result:
        # Fail-safe: keep all stories if API fails
        return list(range(len(batch)))

    # Convert 1-indexed to 0-indexed
    kept = [i - 1 for i in result["unique_indices"] if 1 <= i <= len(batch)]

    groups = result.get("duplicate_groups", [])
    for group in groups:
        dropped_count = len(group.get("dropped", []))
        kept_idx = group.get("kept", 1) - 1
        if dropped_count > 0 and 0 <= kept_idx < len(batch):
            title = batch[kept_idx]["title"][:60]
            reason = group.get("reason", "duplicate topic")
            print(
                f"      Merged {dropped_count + 1} stories → "
                f'"{title}..." ({reason})'
            )

    return kept


# ---------------------------------------------------------------------------
# Pass 2 — Cross-batch title reconciliation
# ---------------------------------------------------------------------------

def _cross_batch_dedup(stories, api_key):
    """
    After within-batch dedup, check for remaining duplicates across batches
    using titles only (lightweight call).
    """
    if len(stories) <= 5:
        return stories  # too few to have meaningful cross-batch dupes

    titles_text = "\n".join(
        f"[{i+1}] {s['source']}: {s['title']}"
        for i, s in enumerate(stories)
    )

    prompt = f"""You are a duplicate news story detector. Below are {len(stories)} story titles that survived initial dedup.

Identify any remaining stories that cover the SAME event or topic even with different wording. For each group of duplicates, keep only the best one.

If there are NO duplicates, return ALL indices as unique.

Return ONLY valid JSON:
{{
  "unique_indices": [1, 2, 3],
  "duplicate_groups": [
    {{"kept": 1, "dropped": [5], "reason": "Same topic"}}
  ]
}}

TITLES:
{titles_text}"""

    result = _call_groq(prompt, api_key)
    if not result or "unique_indices" not in result:
        return stories  # fail-safe: keep all

    kept_indices = {i - 1 for i in result["unique_indices"] if 1 <= i <= len(stories)}

    groups = result.get("duplicate_groups", [])
    for group in groups:
        dropped_count = len(group.get("dropped", []))
        kept_idx = group.get("kept", 1) - 1
        if dropped_count > 0 and 0 <= kept_idx < len(stories):
            title = stories[kept_idx]["title"][:60]
            print(
                f"    Cross-batch: Merged {dropped_count + 1} stories → "
                f'"{title}..."'
            )

    return [s for i, s in enumerate(stories) if i in kept_indices]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def semantic_dedupe(stories):
    """
    Use Groq AI to remove topic-level duplicates from the story list.

    Two-pass approach:
      1. Within-batch dedup (batches of ~25 stories)
      2. Cross-batch title reconciliation

    Falls back gracefully if the API is unavailable — keeps all stories.
    """
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        print("Skipping semantic dedup: GROQ_API_KEY not set")
        return stories

    if len(stories) <= 5:
        print(f"Only {len(stories)} stories — skipping semantic dedup")
        return stories

    num_batches = (len(stories) + BATCH_SIZE - 1) // BATCH_SIZE
    print(f"\nSemantic dedup: {len(stories)} stories in {num_batches} batches")
    print("-" * 50)

    # Pass 1: Within-batch dedup
    batches = [
        stories[i : i + BATCH_SIZE]
        for i in range(0, len(stories), BATCH_SIZE)
    ]
    survivors = []

    for idx, batch in enumerate(batches):
        print(f"  Pass 1 — Batch {idx + 1}/{len(batches)} ({len(batch)} stories)...")
        kept_indices = _dedup_batch(batch, idx, api_key)
        batch_survivors = [batch[i] for i in kept_indices if i < len(batch)]
        print(f"    Kept {len(batch_survivors)}/{len(batch)} stories")
        survivors.extend(batch_survivors)

        # Small delay between batches to stay within free-tier rate limits
        if idx < len(batches) - 1:
            time.sleep(1)

    print(f"\n  Pass 1 result: {len(stories)} → {len(survivors)} stories")

    # Pass 2: Cross-batch reconciliation
    if len(batches) > 1:
        print(f"  Pass 2 — Cross-batch check on {len(survivors)} stories...")
        time.sleep(1)  # rate limit courtesy
        final = _cross_batch_dedup(survivors, api_key)
        print(f"  Pass 2 result: {len(survivors)} → {len(final)} stories")
    else:
        final = survivors

    print("-" * 50)
    print(f"Semantic dedup complete: {len(stories)} → {len(final)} unique stories")
    return final
