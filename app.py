"""Newsletter Agent — autonomous editorial agent (Warewe assignment).

Stdlib-only Python. Run:  python3 app.py   ->  http://localhost:8000

Pipeline:  Planning -> Research -> Writing -> Review (self-reflection) -> Output
Tools:     1) multi-source RSS research with ranking + de-duplication
           2) extractive summarizer
           3) email-safe HTML newsletter generator
Modes:     Fully Autonomous  |  Human-in-the-Loop (review / edit / approve)
"""
import html, json, os, re, time, uuid, urllib.parse
import urllib.request, xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
OUTBOX = os.path.join(BASE, "outbox")
HISTORY_FILE = os.path.join(BASE, "history.json")
PORT = int(os.environ.get("PORT", "8000"))

# name -> RSS feed. Public, no API key required.
FEEDS = {
    "Hacker News": "https://hnrss.org/frontpage",
    "BBC Technology": "https://feeds.bbci.co.uk/news/technology/rss.xml",
    "BBC Sport": "https://feeds.bbci.co.uk/sport/rss.xml",
    "BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Business": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "The Verge": "https://www.theverge.com/rss/index.xml",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/index",
    "MIT Tech Review": "https://www.technologyreview.com/feed/",
    "TechCrunch": "https://techcrunch.com/feed/",
    "NASA": "https://www.nasa.gov/rss/dyn/breaking_news.rss",
    "ESPNcricinfo": "https://www.espncricinfo.com/rss/content/story/feeds/0.xml",
    "The Guardian": "https://www.theguardian.com/world/rss",
}
STOP = set("the a an and or of to in for on with latest news weekly create send our "
           "newsletter subscribers about from this that will are is it its as at by "
           "today current recent now week daily".split())
# Topic concepts + synonyms: a story must actually match the asked topic.
SYN = {
 "ai": ["ai","artificial intelligence","llm","large language model","generative ai","machine learning","openai","anthropic","chatgpt","gemini","claude"],
 "agent": ["agent","agents","agentic","autonomous agent","ai assistant"],
 "agents": ["agent","agents","agentic","autonomous agent","ai assistant"],
 "stock": ["stock","stocks","share","shares","sensex","nifty","equity","bse","nse","dalal street"],
 "market": ["market","markets","sensex","nifty","trading","investors"],
 "space": ["space","rocket","satellite","nasa","isro","orbital","spacecraft","launch vehicle"],
 "startup": ["startup","startups","start-up","funding","venture capital","founder","seed round"],
 "startups": ["startup","startups","start-up","funding","venture capital","founder","seed round"],
 "cinema": ["cinema","film","films","movie","movies","bollywood","box office","filmmaker"],
 "film": ["cinema","film","films","movie","movies","bollywood","box office"],
 "bollywood": ["bollywood","cinema","film","movie","box office"],
 "cricket": ["cricket","ipl","wicket","batsman","bowler","test match","odi","t20"],
 "ipl": ["ipl","indian premier league"],
 "health": ["health","fitness","nutrition","disease","doctor","hospital","wellness"],
 "fitness": ["fitness","health","workout","nutrition","exercise"],
 "economy": ["economy","economic","gdp","inflation","rbi","fiscal"],
 "technology": ["technology","tech","software","gadget","smartphone"],
}

def topic_model(goal):
    words, groups, used = keywords(goal), [], set()
    for a, b, label in [("stock","market","stock market"),
                        ("artificial","intelligence","artificial intelligence")]:
        if a in words and b in words:
            groups.append({"label": label,
                           "terms": list(dict.fromkeys(SYN.get(a,[a]) + SYN.get(b,[b]) + [a+" "+b]))})
            used.update([a, b])
    for w in words:
        if w in used or any(g["label"] in (w, w.rstrip("s")) for g in groups):
            continue
        groups.append({"label": w, "terms": SYN.get(w, [w, w.rstrip("s"), w+"s"])})
    g = goal.lower()
    max_age = 3 if re.search(r"\btoday\b", g) else 14 if re.search(r"\b(latest|this week|weekly|current)\b", g) else 60
    return {"words": words, "groups": groups, "max_age_days": max_age}

def _term_hit(text, t):
    return t in text if " " in t else bool(re.search(r"\b" + re.escape(t) + r"\b", text))

def match_info(item, model):
    title, body = item["title"].lower(), (item.get("summary") or "").lower()
    title_g = any_g = 0; score = 0
    for grp in model["groups"]:
        in_t = any(_term_hit(title, t) for t in grp["terms"])
        in_b = any(_term_hit(body, t) for t in grp["terms"])
        title_g += in_t; any_g += (in_t or in_b)
        score += (10 if in_t else 0) + (4 if in_b else 0)
    n = len(model["groups"])
    if n > 1 and title_g == n:
        score += 8
    ok = bool(n) and (any_g == 1 if n == 1 else
                      (any_g == 2 or (title_g >= 1 and score >= 10)) if n == 2 else
                      (any_g >= 2 and title_g >= 1))
    pct = min(99, round(45 + 45 * any_g / max(1, n) + min(9, title_g * 3)))
    return {"pass": ok, "score": score, "title_groups": title_g,
            "any_groups": any_g, "pct": pct}
SAMPLE = [  # only if every live feed is unreachable; always labelled as sample
    {"title": "Sample: AI agents move into everyday workflows", "source": "Sample data",
     "link": "https://example.com/sample-1", "published": "",
     "summary": "Sample data (live feeds unavailable). Teams are using small autonomous agents to research, draft and review routine content, with humans approving the final output."},
    {"title": "Sample: Newsletters get shorter and more personal", "source": "Sample data",
     "link": "https://example.com/sample-2", "published": "",
     "summary": "Sample data (live feeds unavailable). Readers prefer concise, well-structured briefings with clear sources over long generic roundups."},
    {"title": "Sample: Open tools lower the cost of automation", "source": "Sample data",
     "link": "https://example.com/sample-3", "published": "",
     "summary": "Sample data (live feeds unavailable). Free RSS feeds and simple scripts can power a useful research pipeline without paid APIs."},
]

# ---------------------------------------------------------------- tools
def _clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()

def _fetch_feed(name, url, timeout=7):
    req = urllib.request.Request(url, headers={"User-Agent": "NewsletterAgent/2.0 (+local)"})
    root = ET.fromstring(urllib.request.urlopen(req, timeout=timeout).read())
    items = []
    for it in root.iter("item"):
        title, link = _clean(it.findtext("title")), (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        published, published_iso = "", ""
        raw_date = it.findtext("pubDate") or ""
        try:
            dt = parsedate_to_datetime(raw_date).astimezone(timezone.utc)
            published = dt.strftime("%d %b %Y"); published_iso = dt.isoformat()
        except Exception:
            published = _clean(raw_date)[:16]
        desc_raw = it.findtext("description") or ""
        img = ""
        for tag in ("{http://search.yahoo.com/mrss/}content", "{http://search.yahoo.com/mrss/}thumbnail"):
            el = it.find(tag)
            if el is not None and el.get("url"):
                img = el.get("url"); break
        if not img:
            enc = it.find("enclosure")
            if enc is not None and (enc.get("type","").startswith("image") or enc.get("url","").lower().endswith((".jpg",".png",".webp"))):
                img = enc.get("url","")
        if not img:
            m = re.search(r'<img[^>]+src=["\']([^"\']+)', desc_raw)
            img = m.group(1) if m else ""
        for child in it:
            local = child.tag.rsplit("}", 1)[-1]
            if local == "Image" and child.text and not img:
                img = child.text.strip()
            if local == "Source" and child.text:
                name = _clean(child.text)
        if "bing.com/news/apiclick" in link:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
            if qs.get("url"):
                link = qs["url"][0]
        src_el = it.find("source")
        src_name = _clean(src_el.text) if src_el is not None and src_el.text else name
        items.append(clean_story({"title": title, "link": link, "source": src_name,
                      "published": published, "published_iso": published_iso, "image": img,
                      "summary": _clean(desc_raw)[:600]}))
    # Atom feeds (e.g. The Verge) use <entry> with namespaced tags
    if not items:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for e in root.iter("{http://www.w3.org/2005/Atom}entry"):
            title = _clean(e.findtext("a:title", "", ns))
            link_el = e.find("a:link", ns)
            link = link_el.get("href", "") if link_el is not None else ""
            if title and link:
                summ_raw = e.findtext("a:summary", "", ns) or e.findtext("a:content", "", ns) or ""
                m = re.search(r'<img[^>]+src=["\']([^"\']+)', summ_raw)
                raw_iso = _clean(e.findtext("a:published", "", ns))
                try:
                    pub = datetime.fromisoformat(raw_iso.replace("Z", "+00:00")).strftime("%d %b %Y")
                except Exception:
                    pub = raw_iso[:10]
                items.append(clean_story({"title": title, "link": link, "source": name,
                              "published": pub, "published_iso": raw_iso,
                              "image": m.group(1) if m else "",
                              "summary": _clean(summ_raw)[:600]}))
    return items

MONTHS = {m: i + 1 for i, m in enumerate(
    "january february march april may june july august september october november december".split())}
MONTHS.update({m[:3]: v for m, v in list(MONTHS.items())})

def parse_period(goal):
    """Extract requested year/month, e.g. 'ipl 2021' -> {year:2021}. None if absent."""
    m = re.search(r"\b(19\d{2}|20\d{2})\b", goal)
    if not m:
        return None
    month = None
    for name, num in MONTHS.items():
        if re.search(r"\b" + name + r"\b", goal.lower()):
            month = num; break
    return {"year": int(m.group(1)), "month": month}

def keywords(goal):
    words = re.findall(r"[a-z][a-z0-9+#-]{1,}", goal.lower())
    return [w for w in words if w not in STOP and w not in MONTHS
            and (len(w) >= 3 or w in ("ai", "ml"))]

def _norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())

def clean_story(item):
    """Headline must match story: strip trailing '- Source'; summary must be
    real source text, never the headline repeated."""
    title, source = item["title"].strip(), (item.get("source") or "").strip()
    if source and _norm(title).endswith(_norm(source)):
        title = re.sub(r"\s*[-–|]\s*[^\-–|]+$", "", title).strip() or title
    item["title"] = title
    summ = (item.get("summary") or "").strip()
    # Google News descriptions are just "<a>headline</a> Source" -> not a summary
    if _norm(summ).startswith(_norm(title)[:60]) or _norm(summ) == _norm(title):
        summ = ""
    if source and _norm(summ).endswith(_norm(source)) and len(summ) < len(title) + 40:
        summ = ""
    item["summary"] = summ
    return item

def story_date(item):
    iso = item.get("published_iso") or ""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except Exception:
        return None

def tool_research(goal, limit=7):
    """Tool 1: research. Fetch feeds, rank, de-duplicate. If the goal names a
    year/period, ONLY stories published in that period are eligible — current
    news is never passed off as old (or future) news."""
    words, period = keywords(goal), parse_period(goal)
    now_year = datetime.now(timezone.utc).year
    future = bool(period and period["year"] > now_year)
    pool, feeds_ok, feeds_failed = [], [], []
    def _one(item):
        name, url = item
        try:
            return name, _fetch_feed(name, url)
        except Exception:
            return name, []
    feeds = {}
    if words:
        base = " ".join(words)
        if period and not future:
            y = period["year"]
            after = f"{y}-{period['month'] or 1:02d}-01"
            before = (f"{y+1}-01-01" if not period["month"]
                      else f"{y + (period['month'] == 12)}-{period['month'] % 12 + 1:02d}-01")
            # archive search: date operators + year in query, several angles
            for label, q in [("Google News archive", f"{base} {y} after:{after} before:{before}"),
                             ("Google News archive 2", f"{base} {y} results after:{after} before:{before}"),
                             ("Google News archive 3", f"{base} {y} final after:{after} before:{before}")]:
                feeds[label + " search"] = ("https://news.google.com/rss/search?q="
                    + urllib.parse.quote_plus(q) + "&hl=en-IN&gl=IN&ceid=IN:en")
            for label, q in [("Bing News search", f"{base} {y}"),
                             ("Bing News archive 2 search", f"{base} {y} final"),
                             ("Bing News archive 3 search", f"{base} {y} results")]:
                feeds[label] = ("https://www.bing.com/news/search?q="
                    + urllib.parse.quote_plus(q) + "&format=rss")
        elif future:
            # No story can be published in a future year yet: search preview
            # coverage ABOUT that year, keep real publication dates, say so.
            q = urllib.parse.quote_plus(f"{base} {period['year']}")
            feeds["Google News search"] = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
            feeds["Bing News search"] = f"https://www.bing.com/news/search?q={q}&format=rss"
        else:
            q = urllib.parse.quote_plus(base)
            feeds["Google News search"] = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
            feeds["Google News India search"] = f"https://news.google.com/rss/search?q={q}+India&hl=en-IN&gl=IN&ceid=IN:en"
            feeds["Bing News search"] = f"https://www.bing.com/news/search?q={q}&format=rss"
            syn = " ".join(dict.fromkeys(t for g in topic_model(goal)["groups"] for t in g["terms"][:4]))
            if syn and syn != base:
                feeds["Google News topic search"] = ("https://news.google.com/rss/search?q="
                    + urllib.parse.quote_plus(syn) + "&hl=en-IN&gl=IN&ceid=IN:en")
                feeds["Bing News topic search"] = ("https://www.bing.com/news/search?q="
                    + urllib.parse.quote_plus(syn) + "&format=rss")
    if not period:  # curated feeds are current-only; useless for archive goals
        feeds.update(FEEDS)
    with ThreadPoolExecutor(max_workers=max(1, len(feeds))) as ex:
        for name, got in ex.map(_one, feeds.items()):
            for it in got:
                it["_feed"] = name
            if got:
                pool += got; feeds_ok.append(name)
            else:
                feeds_failed.append(name)
    scanned = len(pool)
    # ---- period filter: exact year (and month), undated rejected ----
    rejected_period = 0
    if period and not future:
        kept = []
        for item in pool:
            dt = story_date(item)
            if dt and dt.year == period["year"] and (not period["month"] or dt.month == period["month"]):
                kept.append(item)
            else:
                rejected_period += 1
        pool = kept
    rejected_old = 0
    if not period:  # today/latest/current goals never answered with old news
        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=topic_model(goal)["max_age_days"])
        kept = []
        for item in pool:
            dt = story_date(item)
            if dt and cutoff <= dt <= datetime.now(timezone.utc) + timedelta(days=1):
                kept.append(item)
            else:
                rejected_old += 1
        pool = kept
    if not pool:
        note = (f"No stories published in {period['year']} were found in the archives searched; "
                "current news was NOT substituted." if period and not future else
                "Live feeds unreachable.")
        return [], {"source": "no matching stories", "feeds_ok": feeds_ok,
                    "feeds_failed": feeds_failed, "pool": scanned, "period": period,
                    "future": future, "rejected_period": rejected_period, "rejected_old": rejected_old, "note": note}
    seen_t, seen_l, unique = set(), set(), []
    for item in pool:  # de-dupe by normalised title AND link
        key = _norm(item["title"])[:80]
        link_key = re.sub(r"[?#].*$", "", item["link"].lower())
        if key and key not in seen_t and link_key not in seen_l:
            seen_t.add(key); seen_l.add(link_key); unique.append(item)
    model = topic_model(goal)
    infos = {id(i): match_info(i, model) for i in unique}
    def score(item):
        s = infos[id(item)]["score"]
        if period and str(period["year"]) in item["title"]:
            s += 5
        s += 2 if len(item["summary"]) >= 80 else 0.5 if item["summary"] else 0
        return s + (0.5 if item.get("image") else 0)
    # strict threshold: off-topic rejected outright, never used as filler
    ranked = sorted([i for i in unique if infos[id(i)]["pass"]], key=score, reverse=True)
    rejected_offtopic = len(unique) - len(ranked)
    picked, per_source = [], Counter()
    for item in ranked:
        tset = set(re.findall(r"[a-z]{4,}", item["title"].lower()))
        if any(len(tset & set(re.findall(r"[a-z]{4,}", p["title"].lower()))) >= max(4, len(tset) * 0.6) for p in picked):
            continue
        if per_source[item["source"]] < 3:
            item = {**item, "relevance": round(score(item), 1), "relevance_pct": infos[id(item)]["pct"]}
            picked.append(item); per_source[item["source"]] += 1
        if len(picked) >= limit:
            break
    def _og(item):  # enrich missing image + real description from article page
        if item.get("image") and len(item.get("summary", "")) >= 80:
            return item
        try:
            req = urllib.request.Request(item["link"], headers={"User-Agent": "Mozilla/5.0 NewsletterAgent/2.0"})
            page = urllib.request.urlopen(req, timeout=5).read(300000).decode("utf-8", "ignore")
            if not item.get("image"):
                m = re.search(r'property=["\']og:image["\'][^>]+content=["\']([^"\']+)', page) or \
                    re.search(r'content=["\']([^"\']+)["\'][^>]+property=["\']og:image', page)
                if m:
                    item["image"] = html.unescape(m.group(1))
            if len(item.get("summary", "")) < 80:
                m = re.search(r'property=["\']og:description["\'][^>]+content=["\']([^"\']+)', page) or \
                    re.search(r'name=["\']description["\'][^>]+content=["\']([^"\']+)', page)
                if m and len(_clean(m.group(1))) >= 60:
                    item["summary"] = _clean(m.group(1))[:600]
                    clean_story(item)
        except Exception:
            pass
        return item
    with ThreadPoolExecutor(max_workers=7) as ex:
        picked = list(ex.map(_og, picked))
    for i in picked:
        words_n = len((i.get("summary", "") + " " + i.get("title", "")).split())
        i["reading_min"] = max(2, min(6, round(words_n / 22)))
        i.setdefault("image", "")
        i.pop("_feed", None)
    note = ""
    if future:
        note = (f"{period['year']} has not happened yet, so these are preview stories "
                f"published in {now_year} or earlier ABOUT {period['year']} — each story "
                "shows its real publication date.")
    elif len(picked) < 5 and not period:
        note = (f"Only {len(picked)} stories actually matched the goal in the last "
                f"{model['max_age_days']} days; off-topic and older stories were "
                "rejected, not substituted.")
    elif period and len(picked) < 5:
        note = (f"Only {len(picked)} stories published in {period['year']} matched in the "
                "archives searched; newer stories were rejected, not substituted.")
    return picked, {"source": "live RSS archive" if period and not future else "live RSS",
                    "feeds_ok": feeds_ok, "feeds_failed": feeds_failed,
                    "pool": scanned, "period": period, "future": future,
                    "rejected_period": rejected_period, "rejected_old": rejected_old, "rejected_offtopic": rejected_offtopic, "note": note}

def tool_summarize(text, sentences=2):
    """Tool 2: extractive summarizer — first meaningful sentences, trimmed."""
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if len(s.strip()) > 30]
    out = " ".join(parts[:sentences]) or (text or "")[:240].strip()
    return out[:320].rstrip() + ("…" if len(out) > 320 else "")

def tool_html(goal, stories, edition=""):
    """Tool 3: premium email newsletter (inline styles, hero story, images)."""
    date = edition or datetime.now().strftime("%d %B %Y")
    title = goal.strip().rstrip("."); title = title[:1].upper() + title[1:]
    # strip instruction prefix for a clean masthead title
    clean = re.sub(r"^(create|make|write|generate)\s+(a\s+)?(weekly\s+)?newsletter\s+(on|about)\s+", "", title, flags=re.I)
    clean = re.sub(r"\s+and send it.*$", "", clean, flags=re.I).strip() or title
    clean = clean[:1].upper() + clean[1:]
    hero = stories[0] if stories else None
    rest = stories[1:] if len(stories) > 1 else []
    def meta(s):
        return " · ".join(x for x in [s.get("source",""), s.get("published",""),
                        (f"{s.get('reading_min',2)} min read" if s.get("reading_min") else "")] if x)
    hero_html = ""
    if hero:
        img = f'<img src="{html.escape(hero["image"])}" alt="" style="width:100%;height:300px;object-fit:cover;display:block">' if hero.get("image") else ""
        hero_html = f"""{img}<div style="padding:28px 36px 6px">
        <div style="font:700 11px Arial;letter-spacing:.2em;color:#b03a2e">TOP STORY</div>
        <h2 style="margin:10px 0 8px;font:700 30px/1.2 Georgia,serif"><a href="{html.escape(hero['link'])}" style="color:#141310;text-decoration:none">{html.escape(hero['title'])}</a></h2>
        <div style="font:12px Arial;color:#8a8378;margin-bottom:10px">{html.escape(meta(hero))}</div>
        <p style="margin:0;font:16px/1.7 Georgia,serif;color:#3d3a34">{html.escape(hero['summary'])}</p>
        <p style="margin:14px 0 0"><a href="{html.escape(hero['link'])}" style="display:inline-block;background:#141310;color:#fffdf8;padding:11px 20px;font:700 12px Arial;letter-spacing:.1em;text-decoration:none">READ THE FULL STORY</a></p></div>"""
    rows = ""
    for i, s in enumerate(rest, 2):
        thumb = f'<img src="{html.escape(s["image"])}" alt="" style="width:120px;height:88px;object-fit:cover;float:right;margin:0 0 10px 16px">' if s.get("image") else ""
        rows += f"""<article style="padding:22px 36px;border-top:1px solid #e5e0d8;overflow:hidden">{thumb}
          <div style="font:700 11px Arial;letter-spacing:.14em;color:#b03a2e">STORY {i:02d}</div>
          <h3 style="margin:8px 0 6px;font:700 21px/1.25 Georgia,serif"><a href="{html.escape(s['link'])}" style="color:#141310;text-decoration:none">{html.escape(s['title'])}</a></h3>
          <div style="font:12px Arial;color:#8a8378;margin-bottom:8px">{html.escape(meta(s))}</div>
          <p style="margin:0;font:15px/1.65 Georgia,serif;color:#3d3a34">{html.escape(s['summary'])}</p>
          <p style="margin:10px 0 0"><a href="{html.escape(s['link'])}" style="font:700 12px Arial;letter-spacing:.08em;color:#b03a2e;text-decoration:none">READ AT SOURCE →</a></p></article>"""
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(clean)}</title></head>
<body style="margin:0;background:#ece7dc;padding:36px 16px">
<div style="max-width:680px;margin:auto;background:#fffdf8;box-shadow:0 18px 50px rgba(20,19,16,.18)">
  <div style="background:#141310;color:#fffdf8;padding:34px 36px 28px;text-align:center">
    <div style="font:700 11px Arial;letter-spacing:.3em;color:#c9a45c">THE WEEKLY BRIEFING</div>
    <h1 style="margin:14px 0 10px;font:700 38px/1.12 Georgia,serif">{html.escape(clean)}</h1>
    <div style="font:12px Arial;letter-spacing:.14em;color:#b8b1a2">{html.escape(date.upper())} · {len(stories)} STORIES · RESEARCHED BY AN AUTONOMOUS AGENT</div>
  </div>
  {hero_html}{rows}
  <footer style="padding:24px 36px;background:#f4f1ea;font:12px/1.7 Arial;color:#8a8378;text-align:center">
    Compiled by Newsletter Agent · Every story links to its original source<br>Reply to unsubscribe</footer>
</div></body></html>"""

def reflect(goal, stories, meta):
    """Self-reflection: score the draft and report concrete checks."""
    checks, score = [], 100
    n = len(stories)
    checks.append({"label": "Story count", "ok": 5 <= n <= 7,
                   "detail": f"{n} stories selected (target 5–7)"})
    if not 5 <= n <= 7: score -= 15
    linked = all(s.get("link", "").startswith("http") for s in stories)
    checks.append({"label": "Source links", "ok": linked,
                   "detail": "Every story links to its source" if linked else "A story is missing its source link"})
    if not linked: score -= 20
    sources = len({s.get("source") for s in stories})
    checks.append({"label": "Source diversity", "ok": sources >= 3,
                   "detail": f"{sources} different publications"})
    if sources < 3: score -= 10
    short = all(40 <= len(s["summary"]) <= 340 for s in stories)
    checks.append({"label": "Summary length", "ok": short,
                   "detail": "Summaries kept to ≤2 sentences" if short else "A summary is too short or too long"})
    if not short: score -= 10
    model = topic_model(goal)
    on_topic = sum(1 for s in stories if match_info(s, model)["pass"]) if model["groups"] else n
    checks.append({"label": "On-topic", "ok": on_topic >= max(1, n - 2),
                   "detail": f"{on_topic}/{n} stories match the asked topic ({' + '.join(g['label'] for g in model['groups'])})"})
    if on_topic < max(1, n - 2): score -= 15
    period = meta.get("period")
    if period and not meta.get("future") and stories:
        in_period = sum(1 for s in stories
                        if (story_date(s) and story_date(s).year == period["year"]))
        checks.append({"label": "Date accuracy", "ok": in_period == n,
                       "detail": f"{in_period}/{n} stories actually published in {period['year']}"})
        if in_period != n: score -= 30
    if meta.get("note"):
        checks.append({"label": "Period honesty", "ok": True, "detail": meta["note"]})
    if "sample" in meta["source"] or meta["source"] == "no matching stories":
        checks.append({"label": "Live data", "ok": False,
                       "detail": meta.get("note") or "Live feeds unreachable — not passed off as news"})
        score -= 25
    else:
        checks.append({"label": "Live data", "ok": True,
                       "detail": f"{meta['pool']} articles scanned across {len(meta['feeds_ok'])} live feeds"})
    return {"score": max(score, 0), "checks": checks}

# ---------------------------------------------------------------- agent
def run_agent(goal, mode="auto"):
    run_id, steps = uuid.uuid4().hex[:8], []
    def step(name, detail, started):
        steps.append({"step": name, "detail": detail,
                      "ms": round((time.time() - started) * 1000)})
    t0 = time.time()
    step("Planning", f"Goal understood: “{goal}”. Plan: research live sources → "
                     f"rank & de-duplicate → summarise → self-review → generate newsletter.", t0)
    t = time.time()
    raw, meta = tool_research(goal)
    step("Research", f"Tool: web research. Scanned {meta['pool']} articles from "
                     f"{len(meta['feeds_ok'])} feeds ({', '.join(meta['feeds_ok']) or 'none'}); "
                     f"selected {len(raw)} by relevance"
                     + (f"; rejected {meta.get('rejected_period', 0)} outside the requested period"
                        if meta.get("rejected_period") else "")
                     + (f". {meta['note']}" if meta.get("note") else "."), t)
    t = time.time()
    stories = []
    for s in raw:
        summ = tool_summarize(s["summary"]) if len(s["summary"]) >= 40 else ""
        if not summ:  # honest fallback from headline+source+date, never headline repeated
            summ = (f"Reported by {s['source']}" + (f" on {s['published']}" if s.get("published") else "")
                    + ". The full report is linked at the source below.")
        stories.append({**s, "summary": summ})
    step("Writing", "Tool: summarizer. Wrote a headline + ≤2-sentence summary per story.", t)
    t = time.time()
    review = reflect(goal, stories, meta)
    step("Review", f"Self-reflection score {review['score']}/100 — "
                   + "; ".join(c["detail"] for c in review["checks"]), t)
    t = time.time()
    newsletter = tool_html(goal, stories)
    step("Output", "Tool: HTML generator. Newsletter ready"
                   + (" — awaiting human approval." if mode == "hitl" else "."), t)
    result = {"run_id": run_id, "goal": goal, "mode": mode, "steps": steps,
              "stories": stories, "review": review, "newsletter_html": newsletter,
              "source": meta["source"], "feeds_ok": meta["feeds_ok"],
              "feeds_failed": meta["feeds_failed"], "pool": meta["pool"],
              "total_ms": round((time.time() - t0) * 1000),
              "created_at": datetime.now(timezone.utc).isoformat()}
    _save_history(result)
    return result

def _load_history():
    try:
        return json.load(open(HISTORY_FILE))
    except Exception:
        return []

def _save_history(result):
    try:
        hist = _load_history()
        hist.insert(0, {k: result[k] for k in
                        ("run_id", "goal", "mode", "source", "pool", "total_ms", "created_at")})
        json.dump(hist[:25], open(HISTORY_FILE, "w"), indent=1)
    except Exception:
        pass

# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json_body(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            try:
                self._send(200, open(os.path.join(BASE, "index.html"), "rb").read(),
                           "text/html; charset=utf-8")
            except OSError:
                self._send(500, json.dumps({"error": "index.html missing"}))
        elif self.path == "/api/health":
            self._send(200, json.dumps({"ok": True, "service": "newsletter-agent",
                                        "feeds": list(FEEDS)}))
        elif self.path == "/api/history":
            self._send(200, json.dumps({"history": _load_history()}))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        body = self._json_body()
        try:
            if self.path == "/api/run":
                goal = (body.get("goal") or "").strip()[:240]
                if len(goal) < 4:
                    return self._send(400, json.dumps(
                        {"error": "Please enter a clear goal, e.g. “Create a weekly newsletter on latest AI agent news”."}))
                mode = "hitl" if body.get("mode") == "hitl" else "auto"
                self._send(200, json.dumps(run_agent(goal, mode)))
            elif self.path == "/api/render":  # re-render after human edits
                stories = [s for s in body.get("stories", [])
                           if s.get("title") and s.get("link")]
                if not stories:
                    return self._send(400, json.dumps({"error": "No stories left to render."}))
                goal = (body.get("goal") or "Weekly newsletter").strip()[:240]
                self._send(200, json.dumps({"newsletter_html": tool_html(goal, stories)}))
            elif self.path == "/api/send":  # simulated send -> outbox file + log
                newsletter = body.get("html") or ""
                if "<html" not in newsletter.lower():
                    return self._send(400, json.dumps({"error": "Nothing to send yet — run the agent first."}))
                os.makedirs(OUTBOX, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                name = f"newsletter-{stamp}.html"
                with open(os.path.join(OUTBOX, name), "w") as f:
                    f.write(newsletter)
                subject = (body.get("subject") or "Your Weekly Briefing")[:120]
                print(f"[simulated send] To: subscribers · Subject: {subject} · saved outbox/{name}")
                self._send(200, json.dumps({"ok": True, "saved": f"outbox/{name}",
                                            "subject": subject, "bytes": len(newsletter.encode())}))
            else:
                self._send(404, json.dumps({"error": "not found"}))
        except Exception as exc:  # never leak a stack trace to the UI
            self._send(500, json.dumps({"error": f"Agent failed safely: {exc}"}))

if __name__ == "__main__":
    print(f"Newsletter Agent  ->  http://localhost:{PORT}")
    ThreadingHTTPServer(("localhost", PORT), Handler).serve_forever()
