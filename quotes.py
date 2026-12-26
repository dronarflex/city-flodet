"""Plockar ut citat (med vem som sa dem) ur artikelsidor."""
import html
import re
import urllib.request

UA = "Mozilla/5.0 (compatible; CityFlode/1.0)"

VERBS = r"(?:said|says|told|added|admitted|admits|insisted|insists|explained|explains|revealed|reveals|claimed|claims|stated|continued|warned|confirmed|joked|declared|believes|säger|sa|berättar|menar|förklarar|tillägger)"
NAME = r"(?:[A-ZÅÄÖ][\w'’.-]+|de|van|der|da|di)(?:\s(?:[A-ZÅÄÖ][\w'’.-]+|de|van|der|da|di)){0,3}"
QUOTE = re.compile(r"[“”\"]([^“”\"]{2,600})[”\"]")
SV_VERBS = r"(?:säger|sa|berättar|menar|konstaterar|förklarar|tillägger|skriver|fortsätter)"
SV_DASH = re.compile(r"^[–—]\s*(?P<q>.{25,600}?)[,.!?]?\s+(?:" + SV_VERBS + r")\s+(?P<n>(?:[A-ZÅÄÖ][\w'’.-]+)(?:\s[A-ZÅÄÖ][\w'’.-]+){0,2})")
SV_DASH_PLAIN = re.compile(r"^[–—]\s*(?P<q>.{25,600})$")
AFTER_NAME = re.compile(r"^[\s,]*(?:" + VERBS + r"\s+(?P<a>" + NAME + r")|(?P<b>" + NAME + r")\s+" + VERBS + r"|(?P<pron>he|she|han|hon)\s+" + VERBS + r")")
BEFORE_NAME = re.compile(r"(?P<n>" + NAME + r")\s+" + VERBS + r"(?:\s+[\w ,’']{0,60})?[:,]\s*$")
SKIP_WHO = {"Before", "After", "Speaking", "Asked", "When", "Earlier", "Later", "Meanwhile", "However", "Also", "Then", "Now", "There", "Here", "His", "Her", "Their", "Our", "My", "Your", "Afterwards", "Elsewhere", "Sources", "Reports", "Many", "Some", "Others", "Fans", "Efter", "Inför", "Enligt", "Nu", "Där", "I’m", "I'm", "You", "Oh", "What", "Why", "In", "On", "At", "He", "She", "It", "They", "The", "But", "And", "This", "That", "We", "I", "Han", "Hon", "Det", "Den"}
BAD = re.compile(r"cookie|subscribe|newsletter|sign up|advert|javascript|©|prenumer|annons", re.I)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-GB,sv;q=0.8"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(1_500_000).decode("utf-8", "replace")


def paragraphs(page):
    # Många sajter lägger artikeltexten som escapad JSON i sidan (\\" , <\\/p>, \\u201c)
    page = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), page)
    page = page.replace('\\"', '"').replace("<\\/", "</").replace("\\n", " ")
    page = re.sub(r"(?is)<(style|noscript|svg|figure|aside|nav|footer|header)\b.*?</\1>", " ", page)
    out = []
    for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", page):
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", p))).strip()
        if t and not BAD.search(t):
            out.append(t)
    return out


def clean_who(w):
    w = re.split(r"\.\s", (w or "").strip(" ,."))[0]
    w = re.sub(r"['’]s$", "", w)
    w = re.sub(r"^(?:Manchester City|Man City|City|Newcastle|Arsenal|Liverpool|Chelsea|Spurs|Tottenham|United)\s+(?:boss|manager|head coach|star|midfielder|defender|striker|forward|goalkeeper|captain|winger)\s+", "", w)
    w = re.sub(r"^(?:boss|manager|head coach|coach|midfielder|defender|striker|forward|goalkeeper|captain|winger|tränaren|stjärnan)\s+", "", w, flags=re.I)
    parts = w.split()
    if len(parts) >= 3 and re.search(r"(?:en|n|arna)$", parts[0]):
        w = " ".join(parts[1:])  # "Liverpoolikonen Jamie Carragher" -> "Jamie Carragher"
    if not w or w.split()[0] in SKIP_WHO or len(w) > 40:
        return ""
    return w


INTRO = re.compile(r"(?P<n>" + NAME + r")(?:'s?|’s?)?\s+" + VERBS + r"\b[^“\"]{0,80}:\s*$")
INTRO2 = re.compile(r"(?P<n>" + NAME + r")\s+(?:to|told|speaking to|said to|säger till|till|sa till)\s+[^:“\"]{2,40}:\s*$")
POSSESSOR = re.compile(r"(?P<n>" + NAME + r")(?:'s|’s)?\s")


def extract(page, limit=3):
    """Strikta regler: ett citat tas bara med om talaren står i samma stycke,
    eller i stycket direkt före som slutar med t.ex. 'Guardiola told BBC Sport:'.
    Hellre inget citat än ett citat med fel person."""
    quotes, intro = [], ""
    for p in paragraphs(page):
        starts_with_quote = p[:1] in "“”\"–—"
        if p[:1] in "–—":
            d = SV_DASH.match(p)
            who = clean_who(d.group("n")) if d else intro
            text = (d.group("q") if d else (SV_DASH_PLAIN.match(p) or {"q": ""})["q"] if SV_DASH_PLAIN.match(p) else "").strip().rstrip(",")
            if who and len(text.split()) >= 6 and text not in [q["text"] for q in quotes]:
                quotes.append({"text": text if text.endswith((".", "!", "?", "…")) else text + ".", "who": who})
                intro = who if not d else intro
            continue
        if not starts_with_quote:
            intro = ""
        para_who = ""
        for m in QUOTE.finditer(p):
            text = m.group(1).strip()
            who = ""
            a = AFTER_NAME.match(p[m.end():])
            if a and (a.group("a") or a.group("b")):
                who = clean_who(a.group("a") or a.group("b"))
            elif a and a.group("pron"):
                # "...," he said. -> bara om ett namn nämns tidigare i samma stycke
                before = p[:m.start()]
                names = [clean_who(x.group("n")) for x in POSSESSOR.finditer(before)]
                names = [n for n in names if n and len(n.split()) >= 1 and n not in ("Sky Sports", "BBC Sport")]
                if names:
                    who = names[0]
            if not who:
                b = BEFORE_NAME.search(p[:m.start()])
                if b:
                    who = clean_who(b.group("n"))
            if not who and m.start() == 0 and intro:
                who = intro
            if not who and para_who and re.match(r"^[\s,]*(?:he|she|han|hon)\s+" + VERBS + r"[.,]?\s*$", p[:m.start()][-30:].split("”")[-1].split('"')[-1]):
                who = para_who  # "A," he said. "B" -> samma talare
            para_who = who or para_who
            if who and len(text.split()) >= 6:
                text = text.rstrip(",")
                if not text.endswith((".", "!", "?", "…")):
                    text += "…"
                if text not in [q["text"] for q in quotes]:
                    quotes.append({"text": text, "who": who})
        # Citat över flera stycken: börjar med " men stängs inte i stycket
        if intro and p[:1] in "“”\"" and not QUOTE.match(p):
            text = p[1:].strip().rstrip("”\"").rstrip(",")
            if len(text.split()) >= 6 and text not in [q["text"] for q in quotes]:
                quotes.append({"text": text if text.endswith((".", "!", "?", "…")) else text + "…", "who": intro})
        i = INTRO.search(p) if len(p) < 160 else None
        i = i or (INTRO2.search(p) if len(p) < 160 else None)
        if i and clean_who(i.group("n")):
            intro = clean_who(i.group("n"))
    quotes.sort(key=lambda q: -min(len(q["text"]), 260))
    return quotes[:limit]


def quotes_for(url, limit=3):
    if "news.google." in url:
        return []
    try:
        return extract(fetch(url), limit)
    except Exception:
        return []


if __name__ == "__main__":
    import sys
    for u in sys.argv[1:]:
        print(u)
        for q in quotes_for(u):
            print("  –", q["who"], ":", q["text"][:160])


# --- Citat direkt i rubriker och ingresser -------------------------------
COLON_Q = re.compile(r"(?:^|[.!?]\s+|…\s*)(?P<n>" + NAME + r"):\s*[“”\"](?P<q>[^“”\"]{20,400})(?:[”\"]|…|$)")
HEAD_Q = re.compile(r"^[‘'“\"](?P<q>[^‘’'“”\"]{12,200})[’'”\"]\s*[-–:]\s*(?P<n>[A-ZÅÄÖ][\w'’.-]+(?:\s[A-ZÅÄÖ][\w'’.-]+){0,2})(?=$|\s+(?:on|says|admits|insists|reveals|explains|säger|om)\b|[,:;.!?])")
SAYS_Q = re.compile(r"[“\"](?P<q>[^“”\"]{20,400})[”\"],?\s+(?:" + VERBS + r")\s+(?P<n>" + NAME + r")")


def from_text(title, summary):
    """Citat som står i rubriken eller ingressen, med tydligt angiven talare."""
    out = []
    for rx, text in ((HEAD_Q, title), (COLON_Q, summary), (SAYS_Q, summary), (COLON_Q, title)):
        for m in rx.finditer(text or ""):
            who, q = clean_who(m.group("n")), m.group("q").strip().rstrip(",")
            if who and len(q.split()) >= 4 and q not in [x["text"] for x in out]:
                out.append({"text": q if q.endswith((".", "!", "?", "…")) else q + ("" if rx is HEAD_Q else "." if rx is SAYS_Q else "…"), "who": who})
    return out
