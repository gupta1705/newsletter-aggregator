"""
Layer 3 - AI Curator
Sends fresh stories to Claude in a single API call.
Selects a flexible number of high-impact stories, reduces funding and
big-company bias, creates a dedicated media/content startup section,
and returns structured JSON.

Provider: Anthropic Claude (claude-sonnet-4-6) via the official SDK.

Token optimisations:
  - ID stitching:   Claude receives only integer IDs + titles + short
                    summaries.  URLs and sources are never sent to the
                    model; they are re-attached locally after the call.
  - Summary cap:    Summaries are truncated to MAX_SUMMARY_WORDS (55)
                    before building the prompt to save input tokens.
  - Structured out: output_config.format pins the response to a strict
                    JSON schema, so no markdown-fence cleanup is needed.

Media classification accuracy:
  - Source context:  Source name is included in each story's context to
                     aid classification.
  - INCLUDE/EXCLUDE: media_startups prompt has explicit vertical
                     inclusion (OTT, streaming, creator tools, ad-tech,
                     etc.) and exclusion lists (D2C, fintech, drones,
                     etc.) with a litmus test question.
  - Self-check:      The model reviews its own placements before
                     returning, catching false positives and missed
                     media stories.
  - Theme lock:      "Media" / "Creator Economy" themes are reserved
                     exclusively for media_startups items.
"""

import os

import anthropic

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 16000
DEFAULT_MIN_STORIES = 5
DEFAULT_MAX_STORIES = 14
# Max words of each story summary sent to the model (saves input tokens)
MAX_SUMMARY_WORDS = 55

# Strict JSON schema for the curated digest. additionalProperties: false is
# required by structured outputs; url/source are re-attached locally afterwards.
_STORY_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "integer"},
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "theme": {"type": "string"},
    },
    "required": ["id", "title", "summary", "theme"],
    "additionalProperties": False,
}

_DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "stories": {"type": "array", "items": _STORY_SCHEMA},
        "media_startups": {"type": "array", "items": _STORY_SCHEMA},
    },
    "required": ["subject", "stories", "media_startups"],
    "additionalProperties": False,
}


def _story_range():
    try:
        min_stories = int(os.environ.get("NEWSLETTER_MIN_STORIES") or DEFAULT_MIN_STORIES)
    except ValueError:
        min_stories = DEFAULT_MIN_STORIES
    try:
        max_stories = int(os.environ.get("NEWSLETTER_MAX_STORIES") or DEFAULT_MAX_STORIES)
    except ValueError:
        max_stories = DEFAULT_MAX_STORIES
    if min_stories < 1:
        min_stories = DEFAULT_MIN_STORIES
    if max_stories < min_stories:
        max_stories = min_stories
    return min_stories, max_stories


def _truncate_summary(text, max_words=MAX_SUMMARY_WORDS):
    """Truncate a summary to at most max_words words to save input tokens."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]) + "..."


def curate(stories, min_stories=None, max_stories=None):
    """
    Use Claude to curate the best stories from a batch.

    Args:
        stories: List of story dicts with title, summary, url, source
        min_stories: Soft minimum story count
        max_stories: Hard maximum story count

    Returns:
        Dict with subject, stories, and media_startups lists.
    """
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise ValueError("ANTHROPIC_API_KEY environment variable is not set")

    env_min, env_max = _story_range()
    min_stories = min_stories or env_min
    max_stories = max_stories or env_max

    # Build a lookup table keyed by 1-based integer ID. URLs and source names
    # are NEVER sent to the model — they are re-attached locally after the API
    # call, which saves output tokens and prevents truncation of long URLs.
    id_lookup = {}  # id (int) -> original story dict
    stories_text_parts = []
    for i, s in enumerate(stories):
        story_id = i + 1
        id_lookup[story_id] = s
        short_summary = _truncate_summary(s.get("summary", ""))
        stories_text_parts.append(
            f"[{story_id}] SOURCE: {s.get('source', 'Unknown')} | TITLE: {s['title']}\n"
            f"SUMMARY: {short_summary}"
        )
    stories_text = "\n\n".join(stories_text_parts)

    prompt = f"""You are an expert startup, media, and technology newsletter editor.
Below are {len(stories)} fresh stories fetched from startup and technology sources.
Each story has a numeric ID in square brackets.

Your editorial policy:
1. Select a flexible number of stories mainly focused on startups. Aim for {min_stories}-{max_stories}, but do not pad weak stories and do not stop early if more stories are genuinely impactful.
2. Impact matters more than a fixed count. Choose stories with strategic, product, market, regulatory, creator-economy, media, AI, consumer, or operating insight.
3. Decrease focus on funding rounds. Include funding only when it reveals a major market shift, unusual founder/company, important investor thesis, or a startup becoming meaningfully more capable.
4. Reduce big-company coverage. Avoid Microsoft, Google, Meta, Apple, Amazon, Netflix, Disney, Nvidia, OpenAI, etc. unless the story directly affects startups, media/content builders, or a large company is backing/acquiring/partnering with a smaller startup.
5. Add a separate "media_startups" section. A story belongs in "media_startups" ONLY if the company or topic is fundamentally about one of these verticals:
   INCLUDE: OTT/streaming platforms, video/audio content startups, podcasting, music tech, publishing/digital media, creator economy tools, content management/CMS, ad-tech, social media platforms, gaming/interactive entertainment, film/TV production tech, news/journalism platforms, influencer marketing tools, AI applied to media/content creation, short-video apps, newsletter platforms, live-streaming, media analytics, digital rights/licensing, content distribution, media M&A or IPOs.
   EXCLUDE: D2C brands (food, fashion, beauty, electronics), fintech, edtech, healthtech, SaaS not related to content, logistics, e-commerce, agritech, drones, electric vehicles, and any company whose core business is NOT media/content even if a founder previously worked in media.
   When in doubt, ask: "Is the company's core product or service about creating, distributing, or monetising media/content?" If NO, it does NOT belong in media_startups.
6. Remove near-duplicate stories that cover the same event from different sources. Keep only the clearest, most original version.
7. Write a crisp 2-sentence summary for each story in plain English.
8. Assign a short theme label to each story. Use "Media" or "Creator Economy" ONLY for stories placed in "media_startups". For the general "stories" list, use labels like: AI, Product, Strategy, India, Consumer, Enterprise, Regulation, Fintech, DeepTech.
9. SELF-CHECK before finalising: Review every story you placed in "media_startups" and verify it passes the INCLUDE/EXCLUDE test from rule 5. Move any false positives to "stories" with an appropriate non-Media theme. Also review "stories" for any items that should be in "media_startups" — OTT, streaming, creator tools, content/media analysis, media IPOs, etc. must go to "media_startups", not "stories".

For each selected story, return the integer id from the input list (so url and
source can be re-attached automatically), the title, a 2-sentence summary, and a
theme label.

STORIES:
{stories_text}"""

    system = (
        "You are an expert newsletter editor. You are extremely precise about "
        "classifying stories into the correct section. A story goes into "
        "media_startups ONLY if its core subject is media, content, entertainment, "
        "creator economy, OTT, streaming, publishing, or ad-tech. D2C consumer "
        "brands, fintech, drones, SaaS, and other non-media companies must NEVER "
        "appear in media_startups."
    )

    client = anthropic.Anthropic()
    print(f"Sending {len(stories)} stories to Claude ({MODEL}) for curation...")

    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        thinking={"type": "adaptive"},
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": _DIGEST_SCHEMA},
        },
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )

    # Structured outputs guarantee the first text block is valid JSON.
    text = next((b.text for b in response.content if b.type == "text"), "")
    return _parse_response(text, id_lookup)


def _stitch_story(item, id_lookup):
    """
    Re-attach url and source from id_lookup using the integer id returned by
    the model.  If the id is missing or unrecognised the story is still kept
    but url/source will be empty strings.
    """
    story_id = item.get("id")
    try:
        story_id = int(story_id)
    except (ValueError, TypeError):
        story_id = None

    original = id_lookup.get(story_id, {}) if story_id is not None else {}
    item["url"] = original.get("url", "")
    item["source"] = original.get("source", "")
    # Remove the id field — downstream layers don't need it
    item.pop("id", None)
    return item


def _parse_response(text, id_lookup=None):
    """Parse the JSON response from Claude, then re-attach metadata."""
    import json

    if id_lookup is None:
        id_lookup = {}

    result = json.loads(text)

    if "subject" not in result or "stories" not in result:
        raise ValueError("Response missing 'subject' or 'stories' field")

    if "media_startups" not in result:
        result["media_startups"] = []

    if not isinstance(result["stories"], list):
        result["stories"] = []
    if not isinstance(result["media_startups"], list):
        result["media_startups"] = []

    # Stitch urls and sources back using the integer id from id_lookup
    result["stories"] = [_stitch_story(s, id_lookup) for s in result["stories"]]
    result["media_startups"] = [_stitch_story(s, id_lookup) for s in result["media_startups"]]

    total = len(result["stories"]) + len(result["media_startups"])
    print(f"AI selected {total} stories ({len(result['media_startups'])} media/content)")
    return result
