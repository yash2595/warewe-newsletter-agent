# The Briefing Room — Autonomous Newsletter Agent

A mini autonomous agent that takes one plain-English goal —

> *"Create a weekly newsletter on latest AI agent news and send it to our subscribers."*

— and does the whole job itself: **plans → researches live sources → writes →
reviews its own draft → generates a send-ready newsletter → simulates the send.**

Built for the Warewe AI Developer assignment. Pure Python standard library,
zero dependencies, no API keys.

## Run

```bash
python3 app.py
# open http://localhost:8000
```

## How the agent works

| Stage | What happens | Tool |
|---|---|---|
| **Planning** | Parses the goal, extracts topic keywords, lays out the pipeline | — |
| **Research** | Fetches 6 live RSS feeds (Hacker News, BBC Technology, The Verge, Ars Technica, MIT Tech Review, TechCrunch), de-duplicates, ranks by goal relevance, keeps source diversity (max 3 per publication) | `tool_research` |
| **Writing** | Extractive summary (≤2 sentences) per story | `tool_summarize` |
| **Review** | Self-reflection: scores the draft /100 against story count, source links, source diversity, summary length, on-topic ratio and live-data checks | `reflect` |
| **Output** | Email-safe HTML newsletter (inline styles, 640px, every story linked to its source) | `tool_html` |

One call does everything: `run_agent(goal)` in `app.py`.

## Modes

- **Fully Autonomous** — runs end to end, no stops.
- **Human-in-the-Loop** — pauses after self-review; the editor can edit headlines
  and summaries, remove stories, then approve. The newsletter is re-rendered
  (`/api/render`) with exactly those edits.

## Interface

Dark editorial "newsroom" UI: assignment desk (goal + mode), live agent pipeline
with per-step timings, self-reflection scorecard, story cards with sources,
newsletter preview, simulated-send log and edition history.

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Service + feed status |
| `POST /api/run` `{goal, mode}` | Run the agent (`mode`: `auto` \| `hitl`) |
| `POST /api/render` `{goal, stories}` | Re-render newsletter after human edits |
| `POST /api/send` `{html, subject}` | Simulated send — saves to `outbox/newsletter-<timestamp>.html` |
| `GET /api/history` | Previous editions (persisted in `history.json`) |

## Reliability

- Every feed fetch has a timeout; a dead feed never breaks the run.
- If **all** feeds are unreachable, clearly-labelled sample data is used and the
  self-review flags it. Sample content is never passed off as real news.
- Bad input returns a clean JSON error; the UI shows it in place, never a stack trace.
- Send is simulated only — no real email leaves the machine.

## Files

```
app.py       agent + tools + HTTP server (stdlib only)
index.html   newsroom frontend (no build step)
outbox/      simulated sends (created on first send)
history.json edition history (created on first run)
```

## Any-topic research
The agent is not limited to AI news. For any goal it builds live search
queries (Google News + Bing News RSS) from the goal keywords and combines
them with 12 curated feeds (BBC Sport/World/Business, NASA, ESPNcricinfo,
Guardian, TechCrunch, etc.). Stories carry images where the source provides
them, relevance % and reading time. Topic presets in the UI: AI Agents,
Cricket, Space & Startups, Stock Market, Cinema, Health & Fitness.

## Accuracy rules
- Any topic/date: stories must match the asked topic concepts (with synonyms,
  e.g. Sensex/Nifty for stock market, Bollywood/film for cinema, ISRO/rocket
  for space). Off-topic stories are rejected outright, never used as filler.
- A named year means stories actually published in that year; "today" means
  the last 3 days, "latest" the last 14 days. Old/undated stories are
  rejected and the rejection counts are shown in the Research step.
- Relevance % is absolute (concept match in title/summary), not relative.

## General agent — any user, any topic
Not a fixed topic list. For any goal (Covid, IPL 2021, quantum computing,
local food, …) the agent extracts the topic, **generates its own search
queries** (exact phrase, latest-developments, analysis, India variant;
archive/future aware), fetches live Google/Bing News RSS plus curated
feeds, ranks by phrase/word match + live search-engine rank, enforces
date accuracy (a named year = published that year; today/latest =
recent only), and **synthesises** what the fetched reports collectively
say (editor's synthesis + takeaways in the UI and newsletter).

Browser mode (GitHub Pages) fetches via rss2json.vercel.app (no per-IP
quota) with fallbacks, and synthesis is extractive. Backend mode
(`python3 app.py`) can use Gemini for synthesis: copy `.env.example` to
`.env`, set `GEMINI_API_KEY` locally (never commit `.env`, never share
the key). Without a key — or if Gemini fails — it falls back to
extractive synthesis automatically. Gemini is grounded only in the
fetched stories; it does not invent facts.
