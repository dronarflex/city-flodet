"""Hämtar fotbollsnyheter från RSS-flöden och skriver news.json.

Körs av GitHub Actions var 15:e minut (se .github/workflows/update.yml).
Kör lokalt med:  python3 build.py
Bara standardbiblioteket behövs.
"""
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (compatible; CityFlode/1.0)"
MAX_AGE = timedelta(days=4)

# (namn, url, prioritet – högre = föredras som huvudkälla)
CITY_FEEDS = [
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/teams/manchester-city/rss.xml", 5),
    ("The Guardian", "https://www.theguardian.com/football/manchestercity/rss", 5),
    ("Sky Sports", "https://www.skysports.com/rss/11679", 4),
    ("Manchester Evening News", "https://www.manchestereveningnews.co.uk/all-about/manchester-city-fc?service=rss", 3),
    ("Google Nyheter", "https://news.google.com/rss/search?q=%22Manchester+City%22+when:3d&hl=sv&gl=SE&ceid=SE:sv", 2),
]
WORLD_FEEDS = [
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/football/rss.xml", 5),
    ("The Guardian", "https://www.theguardian.com/football/rss", 5),
    ("Sky Sports", "https://www.skysports.com/rss/12040", 4),
]

CITY_RE = re.compile(r"\b(man(chester)?\.? city|city|guardiola|haaland|etihad)\b", re.I)
CITY_STRICT = re.compile(r"\b(man(chester)?\.? city|guardiola|haaland|etihad)\b", re.I)
OTHER_CITY = re.compile(r"\b(hull|leicester|bristol|stoke|norwich|cardiff|swansea|birmingham|coventry|lincoln|exeter|bradford|new york|melbourne|mumbai|yokohama|girona|lommel|troyes|palermo|montevideo|bahia|shenzhen|sichuan|kansas|mexico|st\.? louis|leeds)\s+city\b", re.I)


def is_city(t):
    return bool(CITY_STRICT.search(t)) or (bool(re.search(r"\bcity\b|\bcitys\b", t, re.I)) and not OTHER_CITY.search(t))

CATS = [
    ("skada", r"injur|fitness|ruled out|hamstring|knee|ankle|surgery|sidelined|setback|skad|opereras"),
    ("transfer", r"transfer|sign(s|ed|ing)?\b|bid\b|loan|contract|deal\b|fee\b|move to|join(s|ed)?\b|värv|övergång|kontrakt|lån"),
    ("match", r"\d\s?[-–]\s?\d|\bv\b|\bvs\b|beat|draw|win\b|won\b|defeat|highlights|player ratings|line-?up|preview|match|vann|förlor|kryss|mål\b|seger"),
    ("klubb", r"club|owner|charges|115|stadium|financ|academy|board|chairman|klubb|ägar|åtal"),
]
RUMOR_RE = re.compile(r"\b(linked|reportedly|could|eye(s|ing)?|target(s|ing)?|interest(ed)?|considering|weigh(s|ing)?|monitor(s|ing)?|rumou?r|uppges|ryktas|intresse|enligt uppgift)\b", re.I)
SPAM_RE = re.compile(r"speltips|odds|betting|tv-tid|tv & stream|live ?stream|så ser du|var kan man se|bästa bonus|casino", re.I)
STOP = set("the a an and or of to in on for at with from by as is are was be has have after over into its his her their this that than but not new man city manchester says say said will can v vs how why what who when den det och att som för med till på av är en ett har efter inte".split())


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def clean_text(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def parse_feed(name, url, prio):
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
        if desc.lower().startswith(title.lower()[:40]):
            desc = desc[len(title):].strip(" -–") if len(desc) > len(title) + 20 else ""
        if SPAM_RE.search(title):
            continue
        out.append({"title": title, "summary": desc if len(desc) <= 300 else desc[:300].rsplit(" ", 1)[0].rstrip(",;:–-") + "…", "url": link, "source": source,
                    "prio": prio, "published": dt.astimezone(timezone.utc).isoformat()})
    print(f"  {name}: {len(out)} nyheter")
    return out


def tokens(t):
    return {w for w in re.findall(r"[a-zåäöéü0-9]+", t.lower()) if len(w) > 2 and w not in STOP}


def similar(a, b):
    if not a or not b:
        return False
    inter = len(a & b)
    return inter >= 3 and inter / min(len(a), len(b)) >= 0.4 or inter >= 2 and inter / min(len(a), len(b)) >= 0.5


def category(text):
    for cat, rx in CATS:
        if re.search(rx, text, re.I):
            return cat
    return "övrigt"


QUOTE_RE = re.compile(r"[“\"‘']([^“”\"‘’]{14,220}?)[”\"’'](?=[\s,.:;!?–-]|$)")
WHO_END = r"(?=$|\s+(?:on|says|said|admits|insists|claims|reveals|explains|säger|om)\b|[,:;.!?])"


def find_quote(title, summary):
    for text in (title, summary):
        m = QUOTE_RE.search(text)
        if not m or len(m.group(1).split()) < 4:
            continue
        who = ""
        rest = text[m.end():]
        w = re.match(r"\s*[-–:]\s*([A-ZÅÄÖ][\w'’.-]+(?:\s[A-ZÅÄÖ][\w'’.-]+){0,2})" + WHO_END, rest)
        if w:
            who = w.group(1)
        else:
            w = re.search(r"([A-ZÅÄÖ][\w'’.-]+(?:\s[A-ZÅÄÖ][\w'’.-]+){0,2})\s+(?:says|said|admits|insists|claims|reveals|explains|säger|menar)", text)
            if w:
                who = w.group(1)
        return {"text": m.group(1).strip(), "who": who}
    return None


def build(items, limit):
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
        sources = []
        for i in sorted(c["items"], key=lambda i: -i["prio"]):
            if i["source"] not in [s["name"] for s in sources]:
                sources.append({"name": i["source"], "url": i["url"]})
        newest = max(i["published"] for i in c["items"])
        hours = (now - datetime.fromisoformat(newest)).total_seconds() / 3600
        text = " ".join(i["title"] + " " + i["summary"] for i in c["items"])
        cat = category(main["title"])
        if cat == "övrigt":
            cat = category(main["summary"])
        score = 3 * len(sources) + max(0, 10 - hours / 6) + main["prio"] * 0.5
        if cat in ("skada", "transfer"):
            score += 1.5
        quote = None
        for i in sorted(c["items"], key=lambda i: -i["prio"]):
            quote = find_quote(i["title"], i["summary"])
            if quote:
                break
        stories.append({
            "title": main["title"], "summary": main["summary"], "url": main["url"],
            "sources": sources[:5], "published": newest, "category": cat,
            "rumor": bool(RUMOR_RE.search(main["title"])), "quote": quote,
            "score": round(score, 2),
        })
    stories.sort(key=lambda s: -s["score"])
    return stories[:limit]


LAST_RE = re.compile(
    r"(?P<a>(?:[A-Z][\w'&.]+\s)?[A-Z][\w'&.]+)\s(?P<x>\d{1,2})\s?[-–]\s?(?P<y>\d{1,2})\s(?P<b>[A-Z][\w'&.]+(?:\s[A-Z][\w'&.]+)?)")


def last_result(items):
    for it in sorted(items, key=lambda i: i["published"], reverse=True):
        m = LAST_RE.search(it["title"])
        if m and (CITY_STRICT.search(m.group("a")) or CITY_STRICT.search(m.group("b"))):
            is_live = bool(re.search(r"\blive\b", it["title"], re.I)) and \
                datetime.now(timezone.utc) - datetime.fromisoformat(it["published"]) < timedelta(hours=3)
            return {"live": is_live, "text": f'{m.group("a").strip()} {m.group("x")}–{m.group("y")} {m.group("b").strip()}',
                    "date": it["published"], "url": it["url"]}
    return None


def main():
    with ThreadPoolExecutor(8) as ex:
        print("City-flöden:")
        city_raw = [i for r in ex.map(lambda f: parse_feed(*f), CITY_FEEDS) for i in r]
        print("Fotboll i övrigt:")
        world_raw = [i for r in ex.map(lambda f: parse_feed(*f), WORLD_FEEDS) for i in r]

    # Allmänna flöden: City-nyheter flyttas till City-fliken, resten blir "övrig fotboll"
    city_raw += [i for i in world_raw if CITY_STRICT.search(i["title"])]
    world_raw = [i for i in world_raw if not CITY_RE.search(i["title"])]
    # Google-sökningen kan ge träffar om andra "City"-lag
    city_raw = [i for i in city_raw if i["prio"] > 2 or is_city(i["title"])]

    data = {
        "updated": datetime.now(timezone.utc).isoformat(),
        "lastResult": last_result(city_raw),
        "city": build(city_raw, 18),
        "world": build(world_raw, 12),
    }
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"Klar: {len(data['city'])} City-nyheter, {len(data['world'])} övriga.")


if __name__ == "__main__":
    main()
