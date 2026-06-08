"""
Layer 4 - Digest Builder
Renders curated stories into a responsive HTML email using the Jinja2 template.
Archives each issue as an HTML file in the archive/ directory.
"""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

_SCRIPT_DIR = Path(__file__).parent.resolve()
# Set the target timezone once globally
LOCAL_TZ = ZoneInfo("Asia/Kolkata")


def _next_archive_path(archive_dir, date_str):
    archive_path = archive_dir / f"issue-{date_str}.html"
    if not archive_path.exists():
        return archive_path

    # Uses the global LOCAL_TZ
    timestamp = datetime.now(LOCAL_TZ).strftime("%H%M%S")
    archive_path = archive_dir / f"issue-{date_str}-{timestamp}.html"
    counter = 2
    while archive_path.exists():
        archive_path = archive_dir / f"issue-{date_str}-{timestamp}-{counter}.html"
        counter += 1
    return archive_path


def build(digest, archive=True):
    """
    Build the HTML email digest from curated stories.

    Args:
        digest: Dict with subject, stories, and media_startups from the curator

    Returns:
        Rendered HTML string ready for emailing
    """
    template_dir = _SCRIPT_DIR / "templates"
    template_file = "digest.html"
    
    if not (template_dir / template_file).exists():
        raise FileNotFoundError(f"Email template not found: {template_dir / template_file}")

    # Enforce HTML auto-escaping
    env = Environment(
        loader=FileSystemLoader(template_dir),
        autoescape=select_autoescape(["html", "xml"])
    )
    template = env.get_template(template_file)

    stories = digest.get("stories", [])
    media_stories = digest.get("media_startups", [])
    
    # Grab the current local time once to use for both display and archiving
    now_local = datetime.now(LOCAL_TZ)
    
    html = template.render(
        stories=stories,
        media_stories=media_stories,
        date=now_local.strftime("%B %d, %Y"),
        count=len(stories) + len(media_stories),
    )

    if archive:
        date_str = now_local.strftime("%Y-%m-%d")
        archive_dir = _SCRIPT_DIR / "archive"
        archive_dir.mkdir(exist_ok=True)
        
        archive_path = _next_archive_path(archive_dir, date_str)
        archive_path.write_text(html, encoding="utf-8")
        print(f"Digest built and archived: {archive_path}")
    else:
        print("Digest built without archiving")

    return html