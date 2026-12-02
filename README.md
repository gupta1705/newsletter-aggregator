# Newsletter Aggregator

<!-- header:recruiter -->
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![Claude](https://img.shields.io/badge/Curation-Claude-D97757?logo=claude&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/Scheduled-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

> Archived: this pipeline ran on a schedule for TVF in June 2026. Recipient addresses are kept in a repository secret, not in the code.

## Overview

The Newsletter Aggregator is a 5-layer automated pipeline that fetches fresh articles from various technology and startup sources, uses AI to curate the most impactful stories, builds a beautiful HTML email digest, and automatically emails it to a list of subscribers.

## Architecture

The pipeline runs sequentially in 5 distinct layers:
1. **Config Loading**: Reads defined sources and email recipients.
2. **Fetcher**: Pulls recent articles via RSS feeds or intelligent Web Scraping. It automatically handles duplicate detection and avoids previously sent articles.
3. **Curator**: Uses Claude (Anthropic) to filter, select, and summarize the best stories based on a tailored editorial policy, producing structured JSON data. Semantic deduplication also runs on Claude.
4. **Builder**: Renders the AI's curated JSON output into a clean, modern HTML email using Jinja2 templates.
5. **Sender**: Dispatches the finalized email via SMTP/Gmail and updates the local cache to ensure stories are never sent twice.

## Technology Stack

- **Core Language:** Python 3
- **Key Libraries:** 
  - `feedparser` (RSS/Atom feed parsing)
  - `requests` (HTTP requests for scraping & APIs)
  - `beautifulsoup4` (HTML parsing and extraction)
  - `jinja2` (HTML email templating)
  - `python-dotenv` (Secure environment variable management)
  - `anthropic` (Claude API client)
- **AI Provider:** Anthropic Claude (`claude-sonnet-4-6`) - curation, summarization, and semantic deduplication.

## Setup & Configuration

1. **Install Dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
2. **Environment Variables:**
   Create a `.env` file in the project root with your credentials:
   ```env
   ANTHROPIC_API_KEY=your_anthropic_api_key
   GMAIL_USER=your_gmail_address
   GMAIL_APP_PASSWORD=your_gmail_app_password
   ```
3. **Configuration:**
   - **Sources:** Add/remove RSS feeds or websites in `config/sources.json`.
   - **Recipients:** Manage your mailing list in `config/recipients.json`.
   - **AI Prompt:** Fine-tune the editorial policy and focus areas inside `curator.py`.
   - **Email Design:** Modify `templates/digest.html` to change colors, fonts, or layout.

## Usage

Simply run the main orchestrator script to kick off the entire process:
```bash
python main.py
```

---

<sub>Built for The Viral Fever (TVF). Code shared with permission; all rights reserved by TVF.</sub>
