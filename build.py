"""Hämtar fotbollsnyheter från RSS-flöden, plockar citat ur artiklarna och skriver news.json.

Körs av GitHub Actions var 15:e minut (se .github/workflows/update.yml).
Kör lokalt med:  python3 build.py
Bara standardbiblioteket behövs.
"""
import hashlib
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from quotes import from_text, quotes_for

UA = "Mozilla/5.0 (compatible; CityFlode/1.0)"
MAX_AGE = timedelta(days=4)
FOOTBALL = r"fotboll|allsvensk|premier league|champions league|europa league|landslag|blågul|damallsvensk|superettan|\bvm\b|\bem\b|tränare|målvakt|anfallare|värv"

# (namn, url, prioritet – högre = föredras som huvudkälla, krav på rubriken)
CITY_FEEDS = [
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/teams/manchester-city/rss.xml", 5, None),
    ("The Guardian", "https://www.theguardian.com/football/manchestercity/rss", 5, None),
    ("Sky Sports", "https://www.skysports.com/rss/11679", 4, None),
    ("Manchester Evening News", "https://www.manchestereveningnews.co.uk/all-about/manchester-city-fc?service=rss", 4, None),
    ("Evening Standard", "https://www.standard.co.uk/sport/football/manchestercity/rss", 3, None),
    ("Mirror", "https://www.mirror.co.uk/all-about/manchester-city-fc?service=rss", 3, None),
    ("Daily Mail", "https://www.dailymail.co.uk/sport/teampages/manchester-city.rss", 3, None),
    ("Football365", "https://www.football365.com/manchester-city/feed", 3, None),
    ("Google Nyheter", "https://news.google.com/rss/search?q=%22Manchester+City%22+when:3d&hl=sv&gl=SE&ceid=SE:sv", 2, None),
    ("Google News", "https://news.google.com/rss/search?q=%22Man+City%22+OR+%22Manchester+City%22+when:2d&hl=en-GB&gl=GB&ceid=GB:en", 2, None),
]
WORLD_FEEDS = [
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/rss.xml", 5, None),
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml", 5, None),
    ("The Guardian", "https://www.theguardian.com/football/rss", 5, None),
    ("Sky Sports", "https://www.skysports.com/rss/12040", 4, None),
    ("ESPN", "https://www.espn.com/espn/rss/soccer/news", 4, None),
    ("Manchester Evening News", "https://www.manchestereveningnews.co.uk/sport/football/?service=rss", 3, None),
    ("Football365", "https://www.football365.com/feed", 3, None),
    ("talkSPORT", "https://talksport.com/football/feed/", 3, None),
    ("90min", "https://www.90min.com/posts.rss", 2, None),
    ("Expressen", "https://feeds.expressen.se/fotboll/", 3, None),
    ("Aftonbladet", "https://rss.aftonbladet.se/rss2/small/pages/sections/sportbladet/fotboll/", 3, None),
    ("SvD", "https://www.svd.se/feed/articles/category/sport.rss", 3, FOOTBALL),
    ("DN", "https://www.dn.se/rss/sport/", 3, FOOTBALL),
]

CITY_STRICT = re.compile(r"\b(man(chester)?\.? city|guardiola|maresca|haaland|etihad|donnarumma|doku|foden|rodri)\b", re.I)
OTHER_CITY = re.compile(r"\b(hull|leicester|bristol|stoke|norwich|cardiff|swansea|birmingham|coventry|lincoln|exeter|bradford|new york|melbourne|mumbai|yokohama|girona|lommel|troyes|palermo|montevideo|bahia|shenzhen|sichuan|kansas|mexico|st\.? louis|leeds)\s+city\b", re.I)


def is_city(t):
    return bool(CITY_STRICT.search(t)) or (bool(re.search(r"\bcity\b|\bcitys\b", t, re.I)) and not OTHER_CITY.search(t))


CATS = [
    ("skada", r"injur|fitness|ruled out|hamstring|knee|ankle|surgery|sidelined|setback|skad|opereras"),
    ("transfer", r"transfer|sign(s|ed|ing)?\b|bid\b|loan|contract|deal\b|fee\b|move to|join(s|ed)?\b|värv|övergång|kontrakt|lån|gossip"),
    ("match", r"\d\s?[-–]\s?\d|\bv\b|\bvs\b|beat|draw|win\b|won\b|defeat|highlights|player ratings|line-?up|preview|match|vann|förlor|kryss|mål\b|seger|ratings"),
    ("klubb", r"club|owner|charges|115|stadium|financ|academy|board|chairman|klubb|ägar|åtal|verdict|appeal"),
]
RUMOR_RE = re.compile(r"\b(linked|reportedly|could|eye(s|ing)?|target(s|ing)?|interest(ed)?|considering|weigh(s|ing)?|monitor(s|ing)?|rumou?r|gossip|uppges|ryktas|intresse|enligt uppgift)\b", re.I)
SPAM_RE = re.compile(r"speltips|odds|betting|tv-tid|tv & stream|live ?stream|så ser du|var kan man se|bonus|casino|quiz|crossword|wordle|horoscope", re.I)
STOP = set("the a an and or of to in on for at with from by as is are was be has have after over into its his her their this that than but not new man city manchester says say said will can v vs how why what who when den det och att som för med till på av är en ett har efter inte live latest".split())


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def clean_text(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def parse_feed(name, url, prio, need):
    try:
        root = ET.fromstring(fetch(url))
    except Exception as e:  # ett trasigt flöde ska inte stoppa resten
        print(f"  ! {name}: {e}")
        return []
    now = datetime.now(timezone.utc)
    out = []
    for it in root.iter("item"):
        title = clean_text(it.findtext("title"))
        link = (it.findtext("link") or "").strip()
        desc = clean_text(it.findtext("description"))
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if not title or not link.startswith("http") or not (now - MAX_AGE <= dt <= now + timedelta(hours=2)):
            continue
        source = name
        if "news.google" in url:
            src = it.find("source")
            source = clean_text(src.text) if src is not None and src.text else source
            title = re.sub(r"\s+[-–]\s+" + re.escape(source) + r"$", "", title)
            desc = ""  # Google upprepar bara rubriken
        if SPAM_RE.search(title) or (need and not re.search(need, title + " " + desc, re.I)):
            continue
        if desc.lower().startswith(title.lower()[:40]):
            desc = desc[len(title):].strip(" -–") if len(desc) > len(title) + 20 else ""
        if len(desc) > 280:
            desc = desc[:280].rsplit(" ", 1)[0].rstrip(",;:–-") + "…"
        out.append({"title": title, "summary": desc, "url": link, "source": source, "prio": prio,
                    "published": dt.astimezone(timezone.utc).isoformat()})
    print(f"  {name}: {len(out)}")
    return out


def tokens(t):
    return {w for w in re.findall(r"[a-zåäöéü0-9]+", t.lower()) if len(w) > 2 and w not in STOP}


def similar(a, b):
    if not a or not b:
        return False
    inter = len(a & b)
    r = inter / min(len(a), len(b))
    return (inter >= 3 and r >= 0.4) or (inter >= 2 and r >= 0.5)


def category(text):
    for cat, rx in CATS:
        if re.search(rx, text, re.I):
            return cat
    return "övrigt"


def cluster(items, limit):
    items.sort(key=lambda i: (-i["prio"], i["published"]))
    clusters = []
    for it in items:
        tk = tokens(it["title"])
        for c in clusters:
            if similar(tk, c["tk"]):
                c["items"].append(it)
                c["tk"] |= tk
                break
        else:
            clusters.append({"tk": tk, "items": [it]})

    now = datetime.now(timezone.utc)
    stories = []
    for c in clusters:
        main = max(c["items"], key=lambda i: (i["prio"], len(i["summary"])))
        sources, seen = [], set()
        for i in sorted(c["items"], key=lambda i: -i["prio"]):
            if i["source"] not in seen:
                seen.add(i["source"])
                sources.append({"name": i["source"], "url": i["url"]})
        newest = max(i["published"] for i in c["items"])
        hours = (now - datetime.fromisoformat(newest)).total_seconds() / 3600
        cat = category(main["title"])
        if cat == "övrigt":
            cat = category(main["summary"])
        score = 3 * len(sources) + max(0, 10 - hours / 5) + main["prio"] * 0.5 + (1.5 if cat in ("skada", "transfer") else 0)
        stories.append({
            "id": hashlib.md5(main["url"].encode()).hexdigest()[:10],
            "title": main["title"], "summary": main["summary"], "url": main["url"],
            "source": main["source"], "sources": sources[:6], "published": newest,
            "category": cat, "rumor": bool(RUMOR_RE.search(main["title"])),
            "score": round(score, 2), "quotes": [],
            "_urls": [s["url"] for s in sources if "news.google." not in s["url"]][:5],
            "_names": {s["url"]: s["name"] for s in sources},
            "_texts": [(i["title"], i["summary"], i["source"], i["url"]) for i in c["items"]],
        })
    stories.sort(key=lambda s: -s["score"])
    return stories[:limit]


def add_quotes(stories):
    """Alla citat ur alla artiklar om nyheten, ett inlägg per talare och artikel."""
    jobs = [(s, u) for s in stories for u in s["_urls"]]
    with ThreadPoolExecutor(12) as ex:
        results = list(ex.map(lambda j: quotes_for(j[1]), jobs))
    # citat ur artikeltexten först (de är fullständiga), sedan rubriker/ingresser
    found = [(s, {**q, "source": s["_names"].get(u, s["source"]), "url": u}) for (s, u), qs in zip(jobs, results) for q in qs]
    found += [(s, {**q, "source": src, "url": url}) for s in stories for (t, sm, src, url) in s["_texts"] for q in from_text(t, sm)]
    key = lambda x: re.sub(r"\W+", "", x.lower())[:50]
    for s, q in found:
        have = {key(x) for g in s["quotes"] for x in g["parts"]}
        # samma citat kan stå i flera tidningar – ta bara med det som är nytt
        parts = [x for x in q["parts"] if key(x) not in have and not any(key(x) in key2 for key2 in have)]
        if parts and sum(len(x.split()) for x in parts) >= 4:
            s["quotes"].append({**q, "parts": parts, "text": " ".join(parts)})
    for s in stories:
        s.pop("_urls"); s.pop("_names"); s.pop("_texts")
    n = sum(len(s["quotes"]) for s in stories)
    print(f"  {n} citatinlägg från {len(jobs)} artiklar")


def quote_feed(stories):
    out = []
    for s in stories:
        for q in s["quotes"]:
            out.append({**q, "story": s["id"], "title": s["title"], "published": s["published"], "score": s["score"]})
    out.sort(key=lambda q: q["published"], reverse=True)
    return out


LAST_RE = re.compile(
    r"(?P<a>(?:[A-Z][\w'&.]+\s)?[A-Z][\w'&.]+)\s(?P<x>\d{1,2})\s?[-–]\s?(?P<y>\d{1,2})\s(?P<b>[A-Z][\w'&.]+(?:\s[A-Z][\w'&.]+)?)")


def last_result(items):
    for it in sorted(items, key=lambda i: i["published"], reverse=True):
        m = LAST_RE.search(it["title"])
        if m and (CITY_STRICT.search(m.group("a")) or CITY_STRICT.search(m.group("b"))):
            is_live = bool(re.search(r"\blive\b", it["title"], re.I)) and \
                datetime.now(timezone.utc) - datetime.fromisoformat(it["published"]) < timedelta(hours=3)
            return {"live": is_live, "text": f'{m.group("a").strip()} {m.group("x")}–{m.group("y")} {m.group("b").strip()}',
                    "date": it["published"], "url": it["url"], "source": it["source"]}
    return None


def main():
    with ThreadPoolExecutor(10) as ex:
        print("City-flöden:")
        city_raw = [i for r in ex.map(lambda f: parse_feed(*f), CITY_FEEDS) for i in r]
        print("Fotboll i övrigt:")
        world_raw = [i for r in ex.map(lambda f: parse_feed(*f), WORLD_FEEDS) for i in r]

    # Allmänna flöden: City-nyheter flyttas till City-fliken, resten blir "övrig fotboll"
    city_raw += [i for i in world_raw if CITY_STRICT.search(i["title"])]
    world_raw = [i for i in world_raw if not is_city(i["title"])]
    # Google-sökningarna kan ge träffar om andra "City"-lag
    city_raw = [i for i in city_raw if i["prio"] > 2 or is_city(i["title"])]

    city = cluster(city_raw, 60)
    world = cluster(world_raw, 40)
    print("Hämtar citat:")
    add_quotes(city + world)

    data = {
        "updated": datetime.now(timezone.utc).isoformat(),
        "lastResult": last_result(city_raw),
        "sources": sorted({i["source"] for i in city_raw + world_raw}),
        "city": city,
        "world": world,
        "quotes": quote_feed(city),
        "worldQuotes": quote_feed(world),
    }
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"Klar: {len(city)} City-nyheter, {len(world)} övriga, {len(data['quotes'])} City-citat, "
          f"{len(data['worldQuotes'])} övriga citat, {len(data['sources'])} källor.")


if __name__ == "__main__":
    main()
