# Automated Telegram Job Hunter

Zero-cost job alert bot running on GitHub Actions twice daily (**~9:47 AM IST** and **~6:47 PM IST**), sending fresh analytics roles to Telegram.

## Targeting
- **Roles:** Business Analyst, Product Analyst, Data Analyst, Senior Analyst, Growth Analyst, Strategy Analyst, BI Analyst, Analytics / Decision Scientist, Senior Program Manager / Program Manager, Founder's Office / Chief of Staff, GTM / Go-To-Market, Strategy & Operations / Business Strategy / Strategic Initiatives / BizOps
- **Locations:** Delhi NCR (Gurugram, Noida, New Delhi) and Remote
- **Freshness:** Posted within the last 24 hours (`HOURS_OLD = 24`)
- **Excluded Keywords:** intern, internship, fresher, trainee, apprentice, sales executive, telecaller, BPO, data entry, unpaid, google tag manager
- **Excluded Companies:** Blinkit, Eternal, Zomato, Policybazaar, PB Fintech

## Sources
1. **LinkedIn & Naukri** via `python-jobspy` (Gurugram, Delhi, Noida; `hours_old=24`)
2. **LinkedIn HR/TA Posts** via Apify `harvestapi/linkedin-post-search` *(optional, no LinkedIn cookies needed — gracefully skipped if `APIFY_API_TOKEN` is unset)*
3. **We Work Remotely** public RSS feeds
4. **Remote OK** public JSON API
5. **X (Twitter)** hiring posts (<50 likes) via `twikit` *(optional — gracefully skipped if cookies are unset)*

## Local Setup & Dry Run

Requires **Python 3.10+** (`python-jobspy` 1.5+ requires `>=3.10`; GitHub Actions uses `3.11`).

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

# Dry run (prints digest to console, does not modify seen_jobs.json)
.venv/bin/python job_hunter.py
```

To test live Telegram alerts locally, optionally install `python-dotenv` and create a `.env` file (ignored by git):

```env
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
# Optional Apify token for LinkedIn HR/TA posts (no LinkedIn cookies needed):
# APIFY_API_TOKEN=your_apify_token
# Optional burner X cookies:
# X_AUTH_TOKEN=your_auth_token
# X_CT0=your_ct0
```

## Create a Telegram Bot
1. Open Telegram and message `@BotFather`.
2. Send `/newbot`, choose a name and username, and copy the **HTTP API token** (`TELEGRAM_BOT_TOKEN`).
3. Send any message to your new bot in Telegram.
4. Open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in your browser and copy `"chat":{"id": ...}` (`TELEGRAM_CHAT_ID`).

## Configure GitHub Actions
1. Push this repository to a **private** GitHub repository.
2. Go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `TELEGRAM_BOT_TOKEN` *(required)*
   - `TELEGRAM_CHAT_ID` *(required)*
   - `APIFY_API_TOKEN` *(optional — from https://console.apify.com/settings/integrations; free tier gives \$5/mo credits, 3 queries × 10 posts × 2 runs/day ≈ \$3.60/mo)*
   - `X_AUTH_TOKEN` *(optional, from a burner X account)*
   - `X_CT0` *(optional, from a burner X account)*
3. Ensure **Settings → Actions → General → Workflow permissions** allows **Read and write permissions** (the workflow also sets `permissions: contents: write` so it can commit `seen_jobs.json`).
4. Open the **Actions** tab, select **Automated Job Hunter to Telegram**, and click **Run workflow** once to test.

## Deduplication
URLs are normalized (stripping fragments, trailing slashes, and tracking query params) and stored in `seen_jobs.json` (kept up to 2,000 recent IDs). Do **not** add `seen_jobs.json` to `.gitignore` — GitHub Actions commits it back after each run to prevent duplicate alerts.
