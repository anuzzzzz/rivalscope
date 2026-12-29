# RivalScope

**A morning briefing on every move your competitors make.** Pricing changes, new ads, launches,
hires, funding, press, and whether AI assistants recommend them over you, in one terminal-style
dashboard that refreshes itself every day.

| 60-second overview (no sound) | 3-minute walkthrough with voice |
|---|---|
| [![Watch the overview](docs/overview.jpg)](https://drive.google.com/file/d/1JU6uWYyYpL4rXEEmOwP7E-y-uZ9-F_5Z/view) | [![Watch the walkthrough](docs/demo.jpg)](https://drive.google.com/file/d/1jRHJ0jWzfmpJbHiCpAPqClrFgzfhukwH/view) |
| [Watch](https://drive.google.com/file/d/1JU6uWYyYpL4rXEEmOwP7E-y-uZ9-F_5Z/view) · [full-quality file](docs/overview.mp4) | [Watch](https://drive.google.com/file/d/1jRHJ0jWzfmpJbHiCpAPqClrFgzfhukwH/view) · [full-quality file](docs/demo.mp4) |

## Why I built it

Marketing and GTM teams track competitors with 5–6 separate tools: Similarweb for traffic, Rival IQ
for social, Foreplay for ads, Brand24 for mentions, Milled for emails, and something new for AI-answer
visibility. That costs roughly $800–1,000 a month, and nobody connects the dots between them.

RivalScope puts all of it in one place and answers the question a marketer actually has each morning:
**what changed since yesterday, and what should I do about it?**

## What it does

1. **Find your competitors.** Describe your product in one line; it suggests 3–6 competitors and you keep the real ones.
2. **Audit every channel.** Website positioning and pricing, Google and Meta ads, LinkedIn / X / YouTube / Reddit,
   SEO keywords, AI-answer visibility (who ChatGPT-style assistants name for buyer questions), press, podcasts,
   Hacker News and Product Hunt launches, GitHub, blog and changelog, hiring, funding, and newsletters.
3. **Watch them daily.** Each refresh is compared with the last one and turned into a feed of movements:
   *"Pricing page: new Team plan at $499/mo with a 14-day trial"*, *"3 new Google ads"*, *"Now named #2 in AI answers
   for 'best RL environment platform' (was not mentioned)"*.
4. **Brief the team.** An AI-written summary of what matters and what to do, on the dashboard and as a Slack or email digest.

**Built for:** founders, GTM engineers and lean marketing teams who need to know what competitors are doing
without stitching tools together.

**Built with:** Python, FastAPI + HTMX (terminal UI), SQLite, Claude (Anthropic API) for discovery, analysis and
change summaries, plus SerpApi, Apify, YouTube Data API, DataForSEO, GitHub, Hacker News and public job-board APIs.

## Run

```bash
cp .env.example .env      # add whatever keys you have
uv sync
uv run uvicorn web.main:app --port 8600     # terminal UI → http://localhost:8600
# (old Streamlit UI still works: uv run streamlit run app.py)
```

Pages: **today** (every movement, AI brief, filters) · overview · ai+search · social · ads · website (with
page-change history) · launches+content (Hacker News, Product Hunt, GitHub, blog, changelog) · emails ·
pr+media · reviews · hiring+company.

## Daily tracking

Every scan is tracked automatically. While the app is running, a scheduler refreshes it:

| Tier | When | Sources |
|---|---|---|
| daily | once a day after 07:00 (catches up if the Mac was asleep) | homepage / pricing / customers / changelog snapshots, news, jobs, YouTube, podcasts, Hacker News, GitHub, blog, competitor emails |
| weekly | every ~7 days, instead of that day's daily | everything daily + social (Apify), ads, keywords, AI answers, Reddit, funding research, reviews, Product Hunt |

Each refresh is compared with the previous data (`rivalscope/events.py`); differences become movements on
the **today** page and in the optional Slack / email digest. Page changes are summarised by Claude
("Pro plan $49 → $59/mo"). A source seen for the first time saves a baseline and reports nothing.

**When something is down.** Without an internet connection a check doesn't start, and it is tried again every
5 minutes. A source that can't be reached keeps its last good data instead of being saved as empty, and an item
is only ever reported as new once. A summary that can't be written keeps its last version and is retried on the
next check.

Run checks by hand or from cron/launchd when the app isn't open:
```bash
uv run python -m rivalscope.tracking 2 daily        # scan 2, daily tier (add --no-digest to skip Slack/email)
uv run python -m rivalscope.tracking --due          # whatever is due now
```
Set `RIVALSCOPE_SCHEDULER=0` to turn the in-app scheduler off.

Apify free plan: max 5 concurrent scrapers, so runs are queued (`APIFY_MAX_CONCURRENT`, default 4).
The X scraper returns little or nothing on the free plan; LinkedIn works.

## Modules and sources

| Tab | Module | Source | Key |
|---|---|---|---|
| AI & Search | AI visibility (AEO) | Claude + web search on generated buyer prompts | ANTHROPIC_API_KEY |
| | Google ranks + AI Overviews | SerpApi | SERPAPI_KEY |
| | Ranked keywords, traffic | DataForSEO Labs (falls back to keywords inferred from site) | DATAFORSEO_* |
| Ads | Google ads | SerpApi Google Ads Transparency Center | SERPAPI_KEY |
| | Meta ads | Apify `apify/facebook-ads-scraper` | APIFY_TOKEN |
| | LinkedIn / TikTok ads | links to ad libraries | – |
| Social | LinkedIn, X, Instagram, TikTok, Facebook | Apify actors (see `modules/social.py`) | APIFY_TOKEN |
| | YouTube channel + creator mentions | YouTube Data API | YOUTUBE_API_KEY |
| Website | Positioning, pricing, customers, CTAs, socials | crawl + Claude | (Claude optional) |
| Reviews & Reddit | Trustpilot | public page (often blocked → link only) | – |
| | Google reviews | Outscraper | OUTSCRAPER_KEY |
| | Reddit | Google site:reddit.com (SerpApi), else Claude web search | SERPAPI_KEY or ANTHROPIC_API_KEY |
| PR & Media | News (tagged funding/launch/M&A/people) | Google News RSS | – |
| | Podcasts | iTunes Search API | – |
| Hiring & Company | Open roles | Greenhouse / Lever / Ashby public APIs, Google Jobs fallback | – |
| | Funding, leadership, M&A | Claude + web search, SEC Form D | ANTHROPIC_API_KEY |
| Website | Page changes (home, pricing, customers, changelog) | daily snapshots + Claude diff summary | – |
| Launches + content | Hacker News | Algolia HN API (stories linking to their domain, plus filtered mentions) | – |
| | Product Hunt | SerpApi site:producthunt.com (weekly) | SERPAPI_KEY |
| | GitHub stars, releases, new repos | GitHub API, org linked from their site | GITHUB_TOKEN optional |
| | Blog + changelog | RSS/Atom feed, else the blog/changelog page | – |
| Emails | Newsletters, launch and promo emails | IMAP inbox you subscribe to their lists | NEWSLETTER_* |
| Digest | Morning summary of movements | Slack webhook and/or SMTP | SLACK_WEBHOOK_URL / SMTP_* |

Every module returns the same shape (`modules/base.py`), so adding a source = one new file + one
line in `pipeline.py`.

## Tests

```bash
uv run python -W ignore -m unittest discover tests
```

## MVP caveats
- Reddit's own API is closed to unauthenticated/commercial use, so Reddit comes via Google or Claude search.
- Apify actor input schemas change; if a social platform errors, check that actor's page and fix `ACTORS`.
- Spend / true reach aren't public for competitors; the app shows engagement, views and ad counts.

## Next
- More AI engines in `aeo.py` (OpenAI, Perplexity, Gemini)
- Founder/executive social accounts
- Hosted version (scheduler on a server instead of your Mac), accounts, per-team digests
