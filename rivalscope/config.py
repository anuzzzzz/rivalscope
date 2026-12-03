import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def key(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


MODEL = os.getenv("RIVALSCOPE_MODEL", "claude-sonnet-5-5")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "you@example.com")
DB_PATH = os.getenv("RIVALSCOPE_DB", str(ROOT / "rivalscope.db"))

# Shown in the sidebar so it is obvious which sources are live
KEY_LABELS = {
    "ANTHROPIC_API_KEY": "Claude (discovery, AEO, analysis)",
    "SERPAPI_KEY": "SerpApi (Google, Google Ads, Jobs)",
    "APIFY_TOKEN": "Apify (Meta ads, social posts)",
    "YOUTUBE_API_KEY": "YouTube Data API",
    "DATAFORSEO_LOGIN": "DataForSEO (keywords, traffic)",
    "OUTSCRAPER_KEY": "Outscraper (Google reviews)",
    "NEWSLETTER_APP_PASSWORD": "Newsletter inbox (competitor emails)",
    "SLACK_WEBHOOK_URL": "Slack digest",
    "SMTP_HOST": "Email digest",
}
