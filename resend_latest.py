"""
One-time script: Resends the latest archived newsletter to all current recipients.
Run with: python resend_latest.py
"""

import json
import os
from pathlib import Path
from dotenv import load_dotenv

# Load credentials from .env
load_dotenv()

# Set gmail as provider
os.environ["EMAIL_PROVIDER"] = "gmail"

from sender import send

SCRIPT_DIR = Path(__file__).parent.resolve()

# --- Find the latest archived HTML email ---
archive_dir = SCRIPT_DIR / "archive"
html_files = sorted(archive_dir.glob("issue-*.html"), reverse=True)

if not html_files:
    print("❌ No archived newsletter found in archive/")
    exit(1)

latest = html_files[0]
print(f"📧 Resending: {latest.name}")

html_body = latest.read_text(encoding="utf-8")

# --- Load recipients ---
with open(SCRIPT_DIR / "config" / "recipients.json") as f:
    recipients = json.load(f)

print(f"👥 Sending to {len(recipients)} recipients:")
for r in recipients:
    print(f"   - {r}")

# --- Send ---
subject = f"📰 TVF Newsletter — Resend ({latest.stem.replace('issue-', '')})"
send(subject, html_body, recipients)

print("\n✅ Done! Newsletter resent successfully.")
