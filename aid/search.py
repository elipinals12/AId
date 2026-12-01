"""Web search for fresh facts: Bing/DuckDuckGo results + the text of the top pages, stdlib only.

The AI asks for a search by writing [SEARCH: words] (or we search right away when the question is
clearly about something current). Only the search words go out; no account, no cookies kept.
"""
import base64
import concurrent.futures as cf
import datetime
import html
import itertools
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

TAG = re.compile(r"\[SEARCH:\s*(.*?)\]", re.S | re.I)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
PAGES = 4            # pages read per search
PAGE_CHARS = 1400    # text kept per page
TOTAL_CHARS = 4500   # all results together (~1100 tokens: small memory, and slow to read on CPU)
TIMEOUT = 6

# questions that can't be answered from memory: search before answering, no need to wait for the AI to ask
CURRENT = re.compile(
    r"\b(today|tonight|tomorrow|yesterday|this (week|weekend|month|year)|right now|currently|latest|newest|"
    r"recent(ly)?|news|headlines?|weather|forecast|temperature|prices?|stock market|bitcoin|exchange rate|"
    r"score|who won|election|open now|opening hours|near me|release date|20[2-3]\d|how much (is|are|does|do) .{0,40}cost|"
    r"is it (open|closed|raining|snowing)|"
    r"hoy|mañana|ahora mismo|noticias|clima|precio|aujourd'hui|demain|actualités|météo|prix)\b",
    re.I)
# the AI said it needs the internet instead of using [SEARCH]: do it for it
OFFERED = re.compile(r"search (the |for it on the )?(internet|web|online)|look (it|this) up online|"
                     r"(don't|do not|can't|cannot) (have|access|browse|check)\b.{0,40}\b(internet|real-time|current|"
                     r"up-to-date|latest|live)|my (knowledge|information) (is|may be|might be) (out of date|outdated|limited)", re.I)
WEATHER = re.compile(r"\b(weather|forecast|temperature|rain(ing)?|snow(ing)?|sunny|clima|tiempo|lluvia|météo|pluie)\b", re.I)
FILLER = re.compile(r"\b(what|what's|whats|is|the|will|be|it|in|at|for|today|tonight|tomorrow|this|week|weekend|now|"
                    r"right|current|currently|like|going|to|outside|how|weather|forecast|temperature|rain|raining|snow|"
                    r"snowing|sunny|cold|hot|there|here|near|me|my|area|a|an|do|does|i|need|jacket|umbrella|"
                    r"clima|tiempo|lluvia|météo|pluie|pronóstico|prévisions|hoy|mañana|demain|aujourd'hui|va|llover|"
                    r"pleuvoir|il|quel|temps|qué|hace|en|de|le|la|el)\b|[?¿.!,]", re.I)


@dataclass(eq=False)
class Source:
    title: str
    url: str
    snippet: str
    text: str = ""

    @property
    def site(self) -> str:
        host = urllib.parse.urlparse(self.url).netloc.lower()
        return host[4:] if host.startswith("www.") else host


STOP = set("""a an the is are was were be been am do does did will would can could should shall may might must
who whom whose what which when where why how i me my you your we our it its this that these those there here of in on at
to for from by with about as and or but if so please tell know find out look up search right now currently today
hey hi ok okay just really any some thing things me? anyone""".split())


def keywords(question: str) -> str:
    """'who is the prime minister of the UK right now?' -> 'prime minister UK' (search engines choke on chatty questions)."""
    words = re.findall(r"[\w'’.-]+", question)
    kept = [w for w in words if w.lower().strip(".") not in STOP]
    return " ".join(kept) if len(kept) >= 1 else question


def _relevant(found: list, query: str) -> bool:
    words = {w.lower() for w in re.findall(r"\w{3,}", query)}
    return not words or any(words & set(re.findall(r"\w{3,}", (s.title + " " + s.snippet).lower())) for s in found[:3])


def wants(question: str) -> bool:
    return bool(CURRENT.search(question))


def _get(url: str, data: Optional[bytes] = None) -> str:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if "html" not in r.headers.get("Content-Type", "html"):
            return ""
        raw = r.read(1_500_000)
        enc = r.headers.get_content_charset() or "utf-8"
    return raw.decode(enc, "ignore")


def _strip(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _real_url(href: str) -> str:
    href = html.unescape(href)
    if "uddg=" in href:  # DuckDuckGo redirect link
        href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [href])[0])
    return "https:" + href if href.startswith("//") else href


def _bing_url(href: str) -> str:
    href = html.unescape(href)
    u = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
    if u.startswith("a1"):  # Bing click-tracking link: base64 of the real one
        try:
            return base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode()
        except Exception:
            pass
    return href


def _bing(query: str) -> list[Source]:
    page = _get("https://www.bing.com/search?" + urllib.parse.urlencode({"q": query}))
    out = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', page, re.S):
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        p = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        if a:
            out.append(Source(_strip(a.group(2)), _bing_url(a.group(1)), _strip(p.group(1)) if p else ""))
    return out


def _ddg_html(query: str) -> list[Source]:
    page = _get("https://html.duckduckgo.com/html/", urllib.parse.urlencode({"q": query}).encode())
    links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S)
    return [Source(_strip(t), _real_url(h), _strip(snips[i]) if i < len(snips) else "") for i, (h, t) in enumerate(links)]


def _ddg_lite(query: str) -> list[Source]:
    page = _get("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query}))
    links = re.findall(r'<a[^>]+href="([^"]+)"[^>]+class=.result-link.[^>]*>(.*?)</a>', page, re.S)
    snips = re.findall(r'class=.result-snippet.[^>]*>(.*?)</td>', page, re.S)
    return [Source(_strip(t), _real_url(h), _strip(snips[i]) if i < len(snips) else "") for i, (h, t) in enumerate(links)]


def _wikipedia(query: str) -> list[Source]:
    """Steady fallback for facts about people, places, companies: Wikipedia's own search API."""
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AId/1.0 (helper app)"}),
                                timeout=TIMEOUT) as r:
        hits = json.load(r)["query"]["search"]
    return [Source(h["title"] + " - Wikipedia", "https://en.wikipedia.org/wiki/" + urllib.parse.quote(h["title"].replace(" ", "_")),
                   _strip(h.get("snippet", ""))) for h in hits]


def _engines(query: str) -> list[Source]:
    for engine in (_bing, _ddg_html, _ddg_lite):  # DuckDuckGo often shows bots a puzzle
        try:
            found = [s for s in engine(query)
                     if s.url.startswith("http") and not re.search(r"duckduckgo\.com|bing\.com", s.url)]
            if found and _relevant(found, query):
                return found
        except Exception:
            pass
    return []


def results(question: str) -> list[Source]:
    """Search the question as asked and as bare keywords (engines fumble one or the other), best matches first."""
    kw = keywords(question)
    queries = list(dict.fromkeys([question, kw, " ".join(reversed(kw.split()))]))  # Bing sometimes reads only the 1st word

    def wiki(_q):
        try:
            return _wikipedia(kw)
        except Exception:
            return []
    with cf.ThreadPoolExecutor(len(queries) + 1) as pool:
        lists = list(pool.map(_engines, queries)) + [pool.submit(wiki, kw).result()]
    lists = [x for x in lists if x] or [[]]
    words = {w.lower() for w in re.findall(r"\w{3,}", keywords(question))}
    seen, merged = set(), []
    for rank, group in enumerate(itertools.zip_longest(*lists)):
        for s in group:
            if s and s.url not in seen:
                seen.add(s.url)
                hits = len(words & set(re.findall(r"\w{3,}", (s.title + " " + s.snippet).lower())))
                merged.append((-hits, rank, s))
    return [s for *_, s in sorted(merged, key=lambda x: (x[0], x[1]))]


def page_text(url: str) -> str:
    page = _get(url)
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form|aside)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<(br|/p|/div|/li|/h\d|/tr|/td|/section|/article)\b[^>]*>", "\n", page)
    lines = (" ".join(l.split()) for l in _strip(page).split("\n"))
    return "\n".join(l for l in lines if len(l) > 40)  # drop menus, buttons, crumbs


def _best(text: str, query: str, limit: int) -> str:
    """The paragraphs that share the most words with the question, in page order."""
    words = set(re.findall(r"\w{3,}", query.lower()))
    paras = text.split("\n")
    scored = sorted(range(len(paras)), key=lambda i: -len(words & set(re.findall(r"\w{3,}", paras[i].lower()))))
    keep, size = set(), 0
    for i in scored:
        if size + len(paras[i]) > limit:
            continue
        keep.add(i)
        size += len(paras[i]) + 1
    return "\n".join(paras[i] for i in sorted(keep))


def weather(query: str) -> Source:
    """Weather sites need JavaScript, so ask wttr.in (no key; no place given = guessed from the internet address)."""
    place = " ".join(FILLER.sub(" ", query).split())
    url = "https://wttr.in/" + urllib.parse.quote(place)
    with urllib.request.urlopen(urllib.request.Request(url + "?format=j1", headers={"User-Agent": "curl/8"}),
                                timeout=TIMEOUT) as r:
        d = json.load(r)
    a, c = d["nearest_area"][0], d["current_condition"][0]
    where = ", ".join(x[0]["value"] for x in (a["areaName"], a.get("region"), a["country"]) if x and x[0]["value"])
    lines = [f"Weather in {where}, now: {c['weatherDesc'][0]['value'].strip()}, {c['temp_C']}°C / {c['temp_F']}°F "
             f"(feels like {c['FeelsLikeC']}°C / {c['FeelsLikeF']}°F), humidity {c['humidity']}%, "
             f"wind {c['windspeedKmph']} km/h / {c['windspeedMiles']} mph."]
    for day in d["weather"]:
        noon = day["hourly"][len(day["hourly"]) // 2]
        rain = max(int(h.get("chanceofrain", 0)) for h in day["hourly"])
        snow = max(int(h.get("chanceofsnow", 0)) for h in day["hourly"])
        when = datetime.date.fromisoformat(day["date"])
        date = {0: "Today", 1: "Tomorrow"}.get((when - datetime.date.today()).days, "") + when.strftime(" (%A %d %B)")
        lines.append(f"{date}: {noon['weatherDesc'][0]['value'].strip()}, high {day['maxtempC']}°C / {day['maxtempF']}°F, "
                     f"low {day['mintempC']}°C / {day['mintempF']}°F, chance of rain {rain}%"
                     + (f", chance of snow {snow}%" if snow else "") + ".")
    return Source(f"Weather for {where}", url, "\n".join(lines))


def gather(query: str, on_source: Callable[[Source], None] = lambda s: None,
           cancelled: Callable[[], bool] = lambda: False) -> list[Source]:
    """Search, then read the top pages in parallel. on_source is called as each one comes in."""
    found = []
    if WEATHER.search(query):
        try:
            found.append(weather(query))
            on_source(found[0])
        except Exception:
            pass
    found += results(query)[:PAGES + 2]
    if cancelled():
        return []
    reading = [s for s in found[:PAGES] if "wttr.in" not in s.url]
    pool = cf.ThreadPoolExecutor(PAGES)
    jobs = {pool.submit(page_text, s.url): s for s in reading}
    try:
        for job in cf.as_completed(jobs, timeout=TIMEOUT * 2):
            s = jobs[job]
            try:
                s.text = _best(job.result(), query, PAGE_CHARS)
            except Exception:
                pass
            on_source(s)
            if cancelled():
                break
    except cf.TimeoutError:  # slow sites: go with what we have
        pass
    pool.shutdown(wait=False, cancel_futures=True)
    return found


def as_context(query: str, sources: list[Source]) -> str:
    today = datetime.date.today().strftime("%A %d %B %Y")
    parts = [f"Web search results for \"{query}\" (searched {today}):"]
    left = TOTAL_CHARS
    for i, s in enumerate(sources, 1):
        body = "\n".join(x for x in (s.snippet, s.text) if x)[:left]
        if body:
            parts.append(f"[{i}] {s.title} ({s.site})\n{body}")
            left -= len(body)
        if left < 200:
            break
    return "\n\n".join(parts)
