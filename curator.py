"""
Layer 3 - AI Curator
Sends fresh stories to Groq AI in a single API call.
Selects a flexible number of high-impact stories, reduces funding and
big-company bias, creates a dedicated media/content startup section,
and returns structured JSON.

Token optimisations (2026-06-04):
  Fix 1 - ID stitching:   Groq receives only integer IDs + titles + short
                          summaries.  URLs and sources are never sent to the
                          model; they are re-attached locally after the call.
  Fix 2 - Summary cap:    Summaries are truncated to MAX_SUMMARY_WORDS (55)
                          before building the prompt to stay inside Groq's
                          free-tier 30,000 TPM limit.
  Fix 3 - Native JSON:    response_format={{"type":"json_object"}} is added
                          to the API payload so Groq returns strict JSON
                          without any conversational preamble.

Media classification accuracy (2026-06-04):
  Fix 4 - Source context:  Source name is now included in each story's
                          context sent to the LLM to aid classification.
  Fix 5 - INCLUDE/EXCLUDE: media_startups prompt now has explicit vertical
                          inclusion (OTT, streaming, creator tools, ad-tech,
                          etc.) and exclusion lists (D2C, fintech, drones,
                          etc.) with a litmus test question.
  Fix 6 - Self-check:     Rule 9 forces the LLM to review its own
                          placements before returning, catching false
                          positives and missed media stories.
  Fix 7 - Theme lock:     "Media" / "Creator Economy" themes are reserved
                          exclusively for media_startups items, preventing
                          theme/section mismatch.
"""

import json
import os
import time

import requests


MODELS = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768"]
MAX_RETRIES = 3
RETRY_DELAY_BASE = 10
DEFAULT_MIN_STORIES = 5
DEFAULT_MAX_STORIES = 14
# Fix 2: max words of each story summary sent to the LLM (saves input tokens)
MAX_SUMMARY_WORDS = 55

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"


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
    """Fix 2: Truncate a summary to at most max_words words to save input tokens."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]) + "..."


def curate(stories, min_stories=None, max_stories=None):
    """
    Use Groq to curate the best stories from a batch.

    Args:
        stories: List of story dicts with title, summary, url, source
        min_stories: Soft minimum story count
        max_stories: Hard maximum story count

    Returns:
        Dict with subject, stories, and media_startups lists.
    """
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is not set")

    env_min, env_max = _story_range()
    min_stories = min_stories or env_min
    max_stories = max_stories or env_max

    # Fix 1: Build a lookup table keyed by 1-based integer ID.
    # URLs and source names are NEVER sent to the model — they are re-attached
    # locally after the API call, which saves output tokens and prevents
    # truncation of long URLs inside the JSON response.
    id_lookup = {}  # id (int) -> original story dict
    stories_text_parts = []
    for i, s in enumerate(stories):
        story_id = i + 1
        id_lookup[story_id] = s
        # Fix 2: truncate the summary before injecting it into the prompt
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

IMPORTANT — your response must be a valid JSON object with exactly this structure:
{{
  "subject": "<newsletter subject line>",
  "stories": [
    {{
      "id": <integer id from the input list>,
      "title": "<story title>",
      "summary": "<2-sentence summary>",
      "theme": "<theme label — NOT Media or Creator Economy>"
    }}
  ],
  "media_startups": [
    {{
      "id": <integer id from the input list>,
      "title": "<story title>",
      "summary": "<2-sentence summary>",
      "theme": "<Media or Creator Economy>"
    }}
  ]
}}

Do NOT include url or source fields — those will be filled in automatically.
Return only the JSON object, no other text.

STORIES:
{stories_text}"""

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    for model_name in MODELS:
        print(f"Sending {len(stories)} stories to Groq ({model_name}) for curation...")

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                payload = {
                    "model": model_name,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a helpful assistant that responds only in valid JSON. "
                                "You are extremely precise about classifying stories into the correct section. "
                                "A story goes into media_startups ONLY if its core subject is media, content, "
                                "entertainment, creator economy, OTT, streaming, publishing, or ad-tech. "
                                "D2C consumer brands, fintech, drones, SaaS, and other non-media companies "
                                "must NEVER appear in media_startups."
                            ),
                        },
                        {
                            "role": "user",
                            "content": prompt,
                        },
                    ],
                    "temperature": 0.15,
                    "max_tokens": 4096,
                    # Fix 3: native JSON mode — forces strict JSON output and
                    # eliminates any conversational preamble from the model.
                    "response_format": {"type": "json_object"},
                }

                response = requests.post(
                    GROQ_API_URL,
                    headers=headers,
                    json=payload,
                    timeout=60,
                )

                if response.status_code == 200:
                    data = response.json()
                    text = data["choices"][0]["message"]["content"].strip()
                    # Fix 1: stitch URLs and sources back from id_lookup
                    return _parse_response(text, id_lookup)

                if response.status_code == 429:
                    wait_time = RETRY_DELAY_BASE * attempt
                    if attempt < MAX_RETRIES:
                        print(f"  Rate limited. Waiting {wait_time}s before retry {attempt+1}/{MAX_RETRIES}...")
                        time.sleep(wait_time)
                    else:
                        print(f"  Rate limited on {model_name} after {MAX_RETRIES} retries. Trying next model...")
                        break
                elif response.status_code == 404:
                    print(f"  Model {model_name} not available. Trying next model...")
                    break
                else:
                    error_detail = response.text[:500]
                    raise RuntimeError(
                        f"Groq API error {response.status_code}: {error_detail}"
                    )

            except requests.exceptions.Timeout:
                wait_time = RETRY_DELAY_BASE * attempt
                if attempt < MAX_RETRIES:
                    print(f"  Request timed out. Waiting {wait_time}s before retry {attempt+1}/{MAX_RETRIES}...")
                    time.sleep(wait_time)
                else:
                    print(f"  Timed out on {model_name} after {MAX_RETRIES} retries. Trying next model...")
                    break

            except requests.exceptions.RequestException as e:
                raise RuntimeError(f"Network error calling Groq API: {e}")

    raise RuntimeError(
        "All Groq models exhausted. Your API key may have hit its daily quota.\n"
        "Options:\n"
        "  1. Wait until quota resets\n"
        "  2. Check your usage at: https://console.groq.com\n"
        "  3. Try running again in a few minutes"
    )


def _stitch_story(item, id_lookup):
    """
    Fix 1: Re-attach url and source from id_lookup using the integer id
    returned by the model.  If the id is missing or unrecognised the story
    is still kept but url/source will be empty strings.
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
    """Parse and validate the JSON response from Groq, then re-attach metadata."""
    if id_lookup is None:
        id_lookup = {}

    # Strip markdown code fences if the model added them despite native JSON mode
    if text.startswith("```"):
        lines = text.split("\n")
        start = 1
        end = len(lines) - 1
        if lines[end].strip() == "```":
            text = "\n".join(lines[start:end]).strip()
        else:
            text = "\n".join(lines[start:]).strip()
        if text.startswith("json"):
            text = text[4:].strip()

    try:
        result = json.loads(text)
    except json.JSONDecodeError as e:
        print("  Warning: Model returned invalid JSON. Attempting cleanup...")
        start_idx = text.find("{")
        end_idx = text.rfind("}") + 1
        if start_idx != -1 and end_idx > start_idx:
            result = json.loads(text[start_idx:end_idx])
        else:
            raise ValueError(f"Could not parse response as JSON: {e}")

    if "subject" not in result or "stories" not in result:
        raise ValueError("Response missing 'subject' or 'stories' field")

    if "media_startups" not in result:
        result["media_startups"] = []

    if not isinstance(result["stories"], list):
        result["stories"] = []
    if not isinstance(result["media_startups"], list):
        result["media_startups"] = []

    # Fix 1: stitch urls and sources back using the integer id from id_lookup
    result["stories"] = [_stitch_story(s, id_lookup) for s in result["stories"]]
    result["media_startups"] = [_stitch_story(s, id_lookup) for s in result["media_startups"]]

    total = len(result["stories"]) + len(result["media_startups"])
    print(f"AI selected {total} stories ({len(result['media_startups'])} media/content)")
    return result
