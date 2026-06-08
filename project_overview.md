# Newsletter Aggregator - Project Overview

This document provides a comprehensive breakdown of the Newsletter Aggregator project, its architecture, technology stack, and file structure.

## Overview & Pipeline Architecture

The Newsletter Aggregator is a 5-layer automated pipeline that fetches fresh articles from various technology and startup sources, uses AI to curate the most impactful stories, builds a beautiful HTML digest, and emails it to a list of subscribers. 

The pipeline runs sequentially:
1. **Config Loading**: Reads sources and recipients.
2. **Fetcher (Layer 2)**: Pulls recent articles via RSS or Web Scraping.
3. **Curator (Layer 3)**: Uses Groq AI to select and summarize the best stories based on a specific editorial policy.
4. **Builder (Layer 4)**: Renders the curated stories into an HTML email using Jinja2.
5. **Sender (Layer 5)**: Dispatches the email via SMTP/Gmail and updates the "seen" cache to prevent sending duplicates in the future.

---

## Technology Stack & Rationale

**Core Language:** Python 3
*Why:* Python is the industry standard for data aggregation, web scraping, and AI integration due to its rich ecosystem of libraries.

**Key Libraries (`requirements.txt`):**
*   **`feedparser`**: Used to parse RSS/Atom feeds reliably. It normalizes different feed formats into standard Python dictionaries.
*   **`requests`**: Handles HTTP requests for web scraping (fetching HTML pages) and making REST API calls to Groq (AI) and Resend (Email).
*   **`beautifulsoup4`**: Extracts text from HTML. Used heavily in the web scraper to find article links and clean up RSS summaries.
*   **`jinja2`**: A powerful templating engine used to generate the final HTML email by injecting Python variables into `digest.html`.
*   **`python-dotenv`**: Loads environment variables and secrets (like API keys and passwords) from the `.env` file into the app securely.

**AI Provider:** Groq
*Why:* Groq is known for its extremely fast inference speeds (using LPUs). The project uses Llama 3 models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) via the Groq API to quickly read dozens of article summaries and output structured JSON.

---

## File Structure & Major Components

### 1. `main.py` (The Orchestrator)
**Purpose:** This is the entry point of the application. It ties all the layers together.
**What it does:** 
*   Loads configuration from `config/`.
*   Calls `fetch_all()`, then passes the results to `curate()`.
*   Applies a final deduplication pass to ensure the AI didn't hallucinate duplicates.
*   Calls `build()` to create the HTML, and `send()` to email it.
*   If the email is successfully sent, it saves the delivered stories to the local cache so they aren't repeated tomorrow.

### 2. `fetcher.py` (The Gatherer)
**Purpose:** Collects stories from configured sources.
**What it does:**
*   **RSS Fetching:** Uses `feedparser` to grab articles.
*   **Web Scraping:** Uses `requests` and `BeautifulSoup` to manually extract links from sites that don't provide RSS feeds. It intelligently ignores navigation links, login pages, etc.
*   **Deduplication & Cache:** Uses `seen_urls.json` and `seen_article_fingerprints.json` to guarantee that if a story was sent in a previous newsletter, it gets skipped. It strictly filters out articles older than 4 days (`CUTOFF_DAYS = 4`).

### 3. `curator.py` (The AI Brain)
**Purpose:** Filters the raw list of articles down to the most impactful ones.
**Where the Magic Happens:** The **Groq Prompt** lives here (Lines 69-106). 
*   **The Prompt:** It instructs the AI to act as an expert editor. It tells the AI to favor strategic insights, reduce focus on big companies (Microsoft, Google, Meta) unless they impact startups, create a dedicated "Media Startups" section, and write 2-sentence summaries.
*   **JSON Enforcement:** It strictly forces the AI to reply in a predefined JSON format so the rest of the Python code can parse it programmatically.
*   **Retry Logic:** It has robust error handling, falling back to different models if one is rate-limited.

### 4. `builder.py` (The Designer)
**Purpose:** Converts the JSON output from the AI into a beautiful HTML email.
**What it does:**
*   Reads the `templates/digest.html` template.
*   Injects the AI's curated stories and media startups into the HTML.
*   **Archiving:** Saves a local copy of the generated HTML email into the `archive/` folder for historical record-keeping.

### 5. `sender.py` (The Postman)
**Purpose:** Delivers the email to your recipients.
**What it does:**
*   Supports multiple providers based on `.env`: Resend API, generic SMTP, or Gmail SMTP.
*   Currently configured to use **Gmail** (`tvfnewsletter@gmail.com`).
*   Constructs a `MIMEMultipart` email containing both a plain-text fallback and the rich HTML body.
*   If no provider is configured, it saves a `.eml` preview file in the `outbox/` folder.

---

## Where the Important Bits Live

*   **Recipient List:** [recipients.json](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/config/recipients.json)
    *   *Here you can add or remove email addresses that will receive the newsletter.*
*   **News Sources:** [sources.json](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/config/sources.json)
    *   *A list of websites and RSS feeds. You can add new sources here by specifying their name, URL, and type (`rss` or `web`).*
*   **The AI Prompt / Instructions:** [curator.py](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/curator.py#L69-L106)
    *   *If you want to change what kind of news the AI selects (e.g., focus more on AI, or focus on a specific country), you edit the text here.*
*   **Email Design / UI:** [digest.html](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/templates/digest.html)
    *   *Contains all the HTML, inline CSS, and Jinja2 loops. Edit this to change colors, fonts, or layout.*
*   **API Keys & Passwords:** [.env](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/.env)
    *   *Holds the `GROQ_API_KEY` and your `GMAIL_APP_PASSWORD`. Never commit this file to version control.*
*   **Memory / State:** [seen_urls.json](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/seen_urls.json) and [seen_article_fingerprints.json](file:///c:/Users/gupta/OneDrive/Desktop/ROOT/TVF/NewsLetter_Agregator/seen_article_fingerprints.json)
    *   *These act as the aggregator's memory. When an email is successfully sent, the URLs and titles of the stories are saved here so the fetcher knows to ignore them tomorrow.*
