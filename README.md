# The Briefing Room — Autonomous Newsletter Agent

Give it one goal in plain English. It does the rest itself.

> *"Create a weekly newsletter on Covid and send it to our subscribers."*

The agent plans the job, builds its own search queries for that topic,
researches live sources, picks the stories that actually match what you
asked for, writes a synthesis of what those reports collectively say,
reviews its own draft, generates a send-ready email newsletter, and
simulates the send. No fixed topic list — any user can type any topic.

**Live demo:** https://yash2595.github.io/warewe-newsletter-agent/
**Repository:** https://github.com/yash2595/warewe-newsletter-agent

![The Briefing Room after a live Covid run — 737 articles scanned, 7 stories selected, self-review 100/100](assets/ui-result.png)

![Demo — goal in, edition out](assets/demo.gif)

## Why I built it this way

Most "newsletter generators" I have seen are templates with a topic list
baked in. That breaks the moment a real user asks for something the
developer did not think of — Covid, IPL 2021, quantum computing, local
food in their city, monsoon farming in Uttar Pradesh.

So this agent is general by design. The topic comes from your goal, the
search queries are generated from that topic at runtime, and every story
has to earn its place: it must match the asked topic, and if you named a
year, it must actually have been published in that year. Ask for
"IPL 2021" and you get 2021 stories — never today's news with the
heading changed. If nothing honest matches, it says so instead of
filling the edition with unrelated filler.

## What a run looks like

![Pipeline, story cards with source, date and relevance, and the newsletter preview](assets/ui-stories.png)

1. **Planning** — extracts the topic from your goal and generates live
   search queries for it (exact phrase, latest developments, analysis,
   India variant; archive- and future-aware).
2. **Research** — fetches Google News and Bing News search feeds plus 12
   curated feeds (Hacker News, BBC, The Verge, Ars Technica, MIT Tech
   Review, TechCrunch, NASA, ESPNcricinfo, The Guardian, and more) in
   parallel, de-duplicates, and ranks by topic match and search rank.
3. **Writing** — a headline and a two-sentence summary per story, plus an
   editor's synthesis with takeaways. With a Gemini key configured, the
   synthesis is written by Gemini, grounded strictly in the fetched
   stories; without one, an extractive synthesis runs instead.
4. **Review** — the agent scores its own draft out of 100: story count,
   source links, source diversity, summary length, on-topic ratio, date
   accuracy, and whether the data is genuinely live.
5. **Output** — an email-safe HTML newsletter (inline styles, every story
   linked to its original source) with a live preview, then a simulated
   send to subscribers.

![Newsletter preview — editor's synthesis and stories, ready to send](assets/newsletter-preview.png)

## Two modes

- **Fully Autonomous** — one click, end to end, no stops.
- **Human-in-the-Loop** — pauses after self-review. Edit headlines and
  summaries, remove stories, approve, and the newsletter re-renders with
  exactly your edits.

## Accuracy rules I would not compromise on

- **Topic match is a gate, not a suggestion.** Off-topic stories are
  rejected outright, never used to pad an edition to 5–7 stories.
- **Dates mean what they say.** A named year means published in that
  year; "today" means the last 3 days; "latest" the last 14. Old or
  undated stories are rejected, and the rejection counts are shown in
  the Research step so you can see what was thrown away and why.
- **Relevance is absolute**, based on how the story matches your topic —
  not a relative percentage dressed up to look impressive.
- **Summaries come from the source.** A headline is never repeated back
  as its own summary.
- **Nothing is invented.** The synthesis — Gemini or extractive — only
  works from the fetched reports. If every feed is unreachable, clearly
  labelled sample data is used and the self-review flags it.

## Run it locally

Zero dependencies. Pure Python standard library backend, one HTML file
frontend, no build step.

```bash
python3 app.py
# open http://localhost:8000
```

### Optional: Gemini synthesis

Copy `.env.example` to `.env` and add your own key:

```bash
cp .env.example .env
# then edit .env:
# GEMINI_API_KEY=your_key_here
# GEMINI_MODEL=gemini-3.5-flash-lite
```

`.env` is git-ignored and must never be committed or shared. Without a
key — or if Gemini fails for any reason — the agent falls back to
extractive synthesis automatically and keeps working.

The live GitHub Pages demo runs the same agent entirely in the browser
(research via an RSS proxy, extractive synthesis). No key is ever
exposed in browser mode.

## Try it with your own topic

Type anything into the goal box — the presets (AI Agents, Covid,
IPL 2021, Quantum Computing, Local Food, Stock Market) are only there
to prove it is not limited to them. A few runs from testing:

| Goal | Result |
|---|---|
| Covid | 737 articles scanned, 7 stories, score 100/100 |
| IPL 2021 | 7/7 stories actually published in 2021, score 100/100 |
| Quantum computing | 7 on-topic stories, score 100/100 |
| Monsoon farming in Uttar Pradesh | 6 stories, Gemini synthesis, score 85/100 |

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Service status, feed list, whether Gemini is configured |
| `POST /api/run` `{goal, mode}` | Run the agent (`mode`: `auto` or `hitl`) |
| `POST /api/render` `{goal, stories}` | Re-render after human edits |
| `POST /api/send` `{html, subject}` | Simulated send, saved to `outbox/` |
| `GET /api/history` | Previous editions |

One function does the whole job if you want it in code:
`run_agent(goal)` in `app.py`.

## Project structure

```
app.py          agent, tools, synthesis, HTTP server (stdlib only)
index.html      newsroom frontend, also runs standalone in the browser
assets/         screenshots and demo GIF from real runs
.env.example    optional Gemini configuration template
outbox/         simulated sends (created on first send)
history.json    edition history (created on first run)
```

## Honest limitations

- Send is simulated — no real email leaves the machine.
- Story images appear where the source provides them; search-feed
  stories sometimes have none.
- Archive topics depend on what the news search indexes still hold;
  when nothing from the asked period exists, the agent reports that
  plainly rather than substituting current news.

---

Built by Yash Mishra for the Warewe AI Developer assignment.
Live: https://yash2595.github.io/warewe-newsletter-agent/
