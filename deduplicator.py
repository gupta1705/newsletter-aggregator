"""
Semantic Deduplicator (Issue 2)
Uses Claude to detect topic-level duplicate stories across different sources,
even when headlines are completely different.

Two-pass approach:
  Pass 1: Within-batch dedup (batches of ~25 stories)
  Pass 2: Cross-batch title reconciliation

Provider: Anthropic Claude (claude-sonnet-4-6) via the official SDK.
Typical run: ~5 API calls total (4 batches + 1 cross-batch).
Fails open — if the API errors, all stories are kept.
"""

import os

import anthropic

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 4096
BATCH_SIZE = 25

# Strict JSON schema shared by both dedup passes.
_DEDUP_SCHEMA = {
    "type": "object",
    "properties": {
        "unique_indices": {"type": "array", "items": {"type": "integer"}},
        "duplicate_groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kept": {"type": "integer"},
                    "dropped": {"type": "array", "items": {"type": "integer"}},
                    "reason": {"type": "string"},
                },
                "required": ["kept", "dropped", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["unique_indices", "duplicate_groups"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------
# Claude API helper
# ---------------------------------------------------------------------------

def _call_claude(prompt, client):
    """Make a single Claude API call. Returns parsed JSON or None on failure."""
    import json

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system="You are a precise duplicate-news detector. Respond only with the requested JSON.",
            output_config={"format": {"type": "json_schema", "schema": _DEDUP_SCHEMA}},
            messages=[{"role": "user", "content": prompt}],
        )
        text = next((b.text for b in response.content if b.type == "text"), "")
        return json.loads(text)
    except anthropic.APIError as e:
        print(f"    Dedup API error: {e}")
        return None
    except (ValueError, KeyError) as e:
        print(f"    Dedup parse error: {e}")
        return None


# ---------------------------------------------------------------------------
# Pass 1 — Within-batch dedup
# ---------------------------------------------------------------------------

def _dedup_batch(batch, batch_idx, client):
    """
    Send a batch of stories to Claude and ask it to identify topic-level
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

Return:
  unique_indices: the 1-based indices to keep (e.g. [1, 3, 5])
  duplicate_groups: for each duplicate group, the kept index, the dropped indices, and a short reason

STORIES:
{stories_text}"""

    result = _call_claude(prompt, client)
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

def _cross_batch_dedup(stories, client):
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

Return:
  unique_indices: the 1-based indices to keep
  duplicate_groups: for each duplicate group, the kept index, the dropped indices, and a short reason

TITLES:
{titles_text}"""

    result = _call_claude(prompt, client)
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
    Use Claude to remove topic-level duplicates from the story list.

    Two-pass approach:
      1. Within-batch dedup (batches of ~25 stories)
      2. Cross-batch title reconciliation

    Falls back gracefully if the API is unavailable — keeps all stories.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Skipping semantic dedup: ANTHROPIC_API_KEY not set")
        return stories

    if len(stories) <= 5:
        print(f"Only {len(stories)} stories — skipping semantic dedup")
        return stories

    client = anthropic.Anthropic()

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
        kept_indices = _dedup_batch(batch, idx, client)
        batch_survivors = [batch[i] for i in kept_indices if i < len(batch)]
        print(f"    Kept {len(batch_survivors)}/{len(batch)} stories")
        survivors.extend(batch_survivors)

    print(f"\n  Pass 1 result: {len(stories)} → {len(survivors)} stories")

    # Pass 2: Cross-batch reconciliation
    if len(batches) > 1:
        print(f"  Pass 2 — Cross-batch check on {len(survivors)} stories...")
        final = _cross_batch_dedup(survivors, client)
        print(f"  Pass 2 result: {len(survivors)} → {len(final)} stories")
    else:
        final = survivors

    print("-" * 50)
    print(f"Semantic dedup complete: {len(stories)} → {len(final)} unique stories")
    return final
