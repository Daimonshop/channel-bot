import os, re, json, html, time, random, requests
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

print("start")
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
for n_, v_ in (("TELEGRAM_TOKEN", TOKEN), ("CHANNEL_ID", CHAT), ("GEMINI_KEY", GKEY)):
    if not v_:
        print("MISSING SECRET:", n_)
API = "https://api.telegram.org/bot" + TOKEN + "/"
MODELS = ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-flash-latest"]
HIST = "news_sent.json"
IR = timezone(timedelta(hours=3, minutes=30))
BBC = "https://feeds.bbci.co.uk/sport/"
SKY = "https://www.skysports.com/rss/"
GN = "https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q="
ESPN = "https://site.api.espn.com/apis/site/v2/sports/"
BLOCK = ("facebook", "instagram", "twitter", "reddit", "youtube", "tiktok", "x.com")
RSS = [
    ("iran", "Google News", GN + quote("Iran national football team when:3d")),
    ("iran", "Google News", GN + quote("Team Melli football when:3d")),
    ("iran", "Google News", GN + quote("Iran volleyball OR Iran wrestling OR Iran basketball when:4d")),
    ("iran", "Google News", GN + quote("Persepolis OR Esteghlal OR Sepahan football when:4d")),
    ("iran", "Google News", GN + quote("Iranian athlete OR Iran taekwondo OR Iran weightlifting when:4d")),
    ("funny", "Google News", GN + quote("funniest OR hilarious OR bizarre OR blooper sports moment when:3d")),
    ("funny", "Google News", GN + quote("football OR basketball OR tennis viral funny moment when:3d")),
    ("funny", "Google News", GN + quote("site:theonion.com sports when:14d")),
    ("football", "BBC Sport", BBC + "football/rss.xml"),
    ("football", "Sky Sports", SKY + "11095"),
    ("tennis", "BBC Sport", BBC + "tennis/rss.xml"),
    ("tennis", "Sky Sports", SKY + "12110"),
    ("tennis", "Google News", GN + "ATP+OR+WTA+tennis+when:1d"),
    ("basketball", "BBC Sport", BBC + "basketball/rss.xml"),
    ("basketball", "Google News", GN + "NBA+when:1d"),
    ("volleyball", "Google News", GN + quote('FIVB OR "Volleyball Nations League" OR "volleyball world championship" when:4d')),
    ("other", "BBC Sport", BBC + "rss.xml"),
    ("other", "Sky Sports", SKY + "12040"),
]
ESPN_NEWS = [("football", "soccer/eng.1"), ("football", "soccer/esp.1"), ("football", "soccer/uefa.champions"), ("basketball", "basketball/nba")]
LEAGUES = [("soccer/eng.1", "لیگ برتر انگلیس"), ("soccer/esp.1", "لالیگا اسپانیا"), ("soccer/ita.1", "سری‌آ ایتالیا"), ("soccer/ger.1", "بوندسلیگا آلمان"), ("soccer/fra.1", "لوشامپیونه فرانسه"), ("soccer/uefa.champions", "لیگ قهرمانان اروپا"), ("soccer/uefa.europa", "لیگ اروپا"), ("basketball/nba", "NBA")]
EMO = {"football": "⚽", "tennis": "🎾", "basketball": "🏀", "volleyball": "🏐", "other": "🏅"}
TAG = {"football": "#فوتبال", "tennis": "#تنیس", "basketball": "#بسکتبال", "volleyball": "#والیبال", "other": "#ورزش"}
WEIGHT = {"iran": 3, "football": 3, "funny": 2, "tennis": 1.2, "basketball": 1.2, "volleyball": 1, "other": 1}
PROMPT = ("You are a Persian sports journalist. Below is a JSON object with two lists: published (Persian headlines already posted on the channel) and items (new English or Persian sports news items). For each item write an ORIGINAL news post in fluent Persian (Farsi): do not copy sentences, rephrase everything in your own words. Use ONLY facts present in the item; if only a headline is given, write two faithful sentences and invent nothing. Write player, team and league names in their common Persian spellings. Keep numbers, dates and scores exact. Keep the text under 600 characters. For items in group iran, set skip to true if the item is about politics, war, sanctions or anything other than sport. Items in group funny are light-hearted, odd or humorous sports stories: write them in a witty, playful but family-friendly Persian tone (no insults, no vulgarity, no politics, no religion) while keeping every fact exact, and set funny to true for them. If the source is a satirical site such as The Onion, the story is fictional: begin the text with the words (طنز و ساختگی) and set satire to true. Return ONLY a JSON array with one object per item: i (the number), skip (true if it is not real sports news or sports satire, for example a quiz, advert, podcast, betting tip, politics or live blog placeholder), dup (true if the item reports the same event or story as any headline in published, or as an earlier item in items), sport (one of football, tennis, basketball, volleyball, other), iran (true ONLY if the news is genuinely about an Iranian team, an Iranian athlete, the Iranian national team or the Iranian league; false if Iran is just mentioned or the news is about other countries), funny (true for humorous items), satire (true for fictional satire), title (short Persian headline, at most 12 words), text (3 or 4 Persian sentences).\n\n")


def load():
    st = {"keys": [], "titles": [], "fx": []}
    if os.path.exists(HIST):
        try:
            d = json.load(open(HIST))
            if isinstance(d, list):
                st["keys"] = d
            elif isinstance(d, dict):
                st.update(d)
        except Exception as e:
            print("history read fail", str(e)[:60])
    return st


def save(st):
    st["keys"] = st["keys"][-3000:]
    st["titles"] = st["titles"][-80:]
    st["fx"] = st["fx"][-400:]
    json.dump(st, open(HIST, "w"), ensure_ascii=False)


def gemini(prompt):
    dead = set()
    for rnd in range(3):
        for md in MODELS:
            if md in dead:
                continue
            url = "https://generativelanguage.googleapis.com/v1beta/models/" + md + ":generateContent"
            try:
                r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=90)
                print("gemini", md, r.status_code)
                if r.status_code == 200:
                    return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                print(r.text[:200])
                if r.status_code == 404:
                    dead.add(md)
                elif r.status_code in (400, 401, 403):
                    return None
            except Exception as e:
                print("gemini error", md, str(e)[:100])
        time.sleep(15 * (rnd + 1))
    return None


def tg(text):
    r = requests.post(API + "sendMessage", data={"chat_id": CHAT, "text": text[:4000], "disable_web_page_preview": "true"}, timeout=60)
    print("telegram:", r.status_code, r.text[:100])
    return r.ok


def send_post(cap, imgs):
    for u in imgs[:3]:
        r = requests.post(API + "sendPhoto", data={"chat_id": CHAT, "photo": u, "caption": cap}, timeout=60)
        print("photo url:", r.status_code, r.text[:90])
        if r.ok:
            return True
        try:
            b = requests.get(u, headers=H, timeout=30).content
            if 8000 < len(b) < 9000000:
                r = requests.post(API + "sendPhoto", data={"chat_id": CHAT, "caption": cap}, files={"photo": ("p.jpg", b)}, timeout=90)
                print("photo file:", r.status_code, r.text[:90])
                if r.ok:
                    return True
        except Exception as e:
            print("photo fail", str(e)[:60])
    return False


def tag(b, n):
    m = re.search("<" + n + r"[^>]*>(.*?)</" + n + ">", b, re.S)
    return re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip() if m else ""


def strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def good_img(u):
    return u.startswith("http") and not re.search(r"logo|default|placeholder|\.svg|\.gif|1x1|pixel", u, re.I)


def rss_img(b):
    out = re.findall(r'<media:thumbnail[^>]*url="([^"]+)"', b) + re.findall(r'<media:content[^>]*url="([^"]+)"', b)
    for e in re.findall(r"<enclosure[^>]+>", b):
        m = re.search(r'url="([^"]+)"', e)
        if "image" in e and m:
            out.append(m.group(1))
    out += re.findall(r'<img[^>]+src="([^"]+)"', html.unescape(b))
    res = []
    for u in out:
        u = html.unescape(u)
        if not good_img(u):
            continue
        if "ichef.bbci.co.uk" in u:
            res.append(re.sub(r"/(?:240|144|320|480)/", "/976/", u, count=1))
        res.append(u)
    return list(dict.fromkeys(res))


def page_image(u):
    try:
        t = requests.get(u, headers=H, timeout=20).text[:300000]
    except Exception as e:
        print("page fail", str(e)[:50])
        return []
    for pat in (r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]*content=["\']([^"\']+)', r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']'):
        m = re.search(pat, t, re.I)
        if m and good_img(html.unescape(m.group(1))):
            return [html.unescape(m.group(1))]
    return []


def gn_image(link):
    try:
        m = re.search(r"/articles/([^?/]+)", link)
        if not m:
            return []
        gid = m.group(1)
        t = requests.get("https://news.google.com/rss/articles/" + gid, headers=H, timeout=20).text
        sg = re.search(r'data-n-a-sg="([^"]+)"', t)
        ts = re.search(r'data-n-a-ts="([^"]+)"', t)
        if not (sg and ts):
            print("gn decode: no params")
            return []
        inner = '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],"' + gid + '",' + ts.group(1) + ',"' + sg.group(1) + '"]'
        body = "f.req=" + quote(json.dumps([[["Fbv4je", inner]]]))
        r = requests.post("https://news.google.com/_/DotsSplashUi/data/batchexecute", headers=dict(H, **{"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}), data=body, timeout=20)
        real = json.loads(json.loads(r.text.split("\n\n")[1])[0][2])[1]
        print("gn real url:", real[:80])
        if any(b in real.lower() for b in ("facebook.com", "instagram.com", "twitter.com", "x.com", "reddit.com", "youtube.com", "tiktok.com")):
            return []
        return page_image(real)
    except Exception as e:
        print("gn image fail", str(e)[:60])
        return []


def rss_items(sport, src, url):
    text = requests.get(url, headers=H, timeout=30).text
    out = []
    for b in re.findall(r"<item[ >].*?</item>", text, re.S):
        title = strip(tag(b, "title"))
        desc = strip(tag(b, "description"))
        s = src
        gn = src == "Google News"
        if gn:
            t, _, p = title.rpartition(" - ")
            if t:
                title, s = t, p
            desc = ""
            if any(k in s.lower() for k in BLOCK):
                continue
        try:
            ts = parsedate_to_datetime(tag(b, "pubDate")).timestamp()
        except Exception:
            ts = 0
        out.append(dict(sport=sport, src=s, title=title, desc=desc, key=tag(b, "link") or title, ts=ts, gn=gn, imgs=[] if gn else rss_img(b)))
    return out


def espn_items(sport, path):
    j = requests.get(ESPN + path + "/news", headers=H, timeout=30).json()
    out = []
    for a in j.get("articles", []):
        try:
            ts = datetime.fromisoformat(a["published"].replace("Z", "+00:00")).timestamp()
        except Exception:
            ts = 0
        link = ((a.get("links") or {}).get("web") or {}).get("href")
        imgs = [i["url"] for i in (a.get("images") or []) if i.get("url") and good_img(i["url"])]
        out.append(dict(sport=sport, src="ESPN", title=strip(a.get("headline")), desc=strip(a.get("description")), key=link or a.get("headline", ""), ts=ts, gn=False, imgs=imgs[:2]))
    return out


def collect():
    items = []
    for s, src, u in RSS:
        try:
            got = rss_items(s, src, u)
            print("rss", src, s, len(got), "with image:", sum(1 for x in got if x["imgs"]))
            items += got
        except Exception as e:
            print("rss fail", src, s, str(e)[:60])
    for s, p in ESPN_NEWS:
        try:
            got = espn_items(s, p)
            print("espn", p, len(got), "with image:", sum(1 for x in got if x["imgs"]))
            items += got
        except Exception as e:
            print("espn fail", p, str(e)[:60])
    return items


def candidates(items, keys):
    now = time.time()
    seen = set()
    fresh = []
    for x in items:
        t = re.sub(r"\W+", "", x["title"].lower())[:50]
        if not t or x["key"] in keys or t in seen or (x["ts"] and now - x["ts"] > 72 * 3600 and x["sport"] != "funny") or (x["ts"] and now - x["ts"] > 14 * 86400):
            continue
        seen.add(t)
        fresh.append(x)
    fresh.sort(key=lambda x: -x["ts"])
    pool = dict(WEIGHT)
    order = []
    while pool:
        s = random.choices(list(pool), weights=list(pool.values()))[0]
        order.append(s)
        del pool[s]
    out = []
    for s in order:
        lst = sorted([x for x in fresh if x["sport"] == s], key=lambda x: (0 if x["imgs"] else 1, -x["ts"]))
        out += lst[:2]
    return out[:12]


def build(title, text, s, iran, src, funny):
    head = ("🇮🇷" if iran else "") + ("😂" if funny else "") + EMO[s] + " " + title
    tags = TAG[s] + (" #ورزش_ایران" if iran else "") + (" #طنز_ورزشی" if funny else "") + " #ورزشی"
    tail = "\n\n(منبع: " + src + ")\n" + tags + "\n" + CHAT
    room = 1024 - len(head) - len(tail) - 2
    sents = re.split(r"(?<=[.!؟?])\s+", text.strip())
    body = " ".join(sents)
    while len(body) > room and len(sents) > 1:
        sents.pop()
        body = " ".join(sents)
    if len(body) > room:
        body = body[:room - 1] + "…"
    return head + "\n\n" + body + tail


def fixtures(day):
    dates = [(day + timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)]
    out = []
    for path, name in LEAGUES:
        n = 0
        total = 0
        ids = set()
        for dt in dates:
            try:
                j = requests.get(ESPN + path + "/scoreboard", params={"dates": dt}, headers=H, timeout=30).json()
            except Exception as e:
                print("fixtures fail", path, dt, str(e)[:60])
                continue
            for ev in j.get("events", []):
                total += 1
                try:
                    if ev.get("id") in ids:
                        continue
                    t = datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(IR)
                    if t.date() != day.date() or ev["status"]["type"]["state"] != "pre":
                        continue
                    cs = ev["competitions"][0]["competitors"]
                    h = [c for c in cs if c.get("homeAway") == "home"][0]["team"]["displayName"]
                    w = [c for c in cs if c.get("homeAway") == "away"][0]["team"]["displayName"]
                    ids.add(ev.get("id"))
                    out.append(dict(league=name, t=t, home=h, away=w, key=name + "|" + h + "|" + w + "|" + t.strftime("%Y%m%d")))
                    n += 1
                except Exception:
                    continue
        print("fixtures", path, "events:", total, "used:", n)
    return out


def fix_msg(fx, label):
    names = sorted({x["home"] for x in fx} | {x["away"] for x in fx})
    fa = gemini("Translate these sports team names to Persian using their common Persian spellings. Return ONLY a JSON object mapping each English name to its Persian name.\n" + json.dumps(names))
    if not isinstance(fa, dict):
        fa = {}
    order = {name: i for i, (_, name) in enumerate(LEAGUES)}
    fx.sort(key=lambda x: (order[x["league"]], x["t"]))
    lines = ["📅 بازی‌های مهم " + label]
    cur = None
    for x in fx[:40]:
        if x["league"] != cur:
            cur = x["league"]
            lines += ["", "🏆 " + cur]
        lines.append("⏰ " + x["t"].strftime("%H:%M") + "  " + fa.get(x["home"], x["home"]) + " - " + fa.get(x["away"], x["away"]))
    lines += ["", "🕐 ساعت‌ها به وقت ایران", "#برنامه_بازی_ها", CHAT]
    return "\n".join(lines)


def main():
    st = load()
    now = datetime.now(IR)
    h = datetime.now(timezone.utc).hour
    if DRY or 16 <= h <= 17:
        fx = [x for x in fixtures(now + timedelta(days=1)) if x["key"] not in st["fx"]]
        if fx:
            msg = fix_msg(fx, "فردا")
            print(msg)
            if not DRY and tg(msg):
                st["fx"] += [x["key"] for x in fx]
                save(st)
    cand = candidates(collect(), set(st["keys"]))
    print("candidates:", len(cand))
    if not cand:
        return
    data = {"published": st["titles"][-30:], "items": [dict(i=i, group=x["sport"], source=x["src"], title=x["title"], summary=x["desc"][:700]) for i, x in enumerate(cand)]}
    j = gemini(PROMPT + json.dumps(data, ensure_ascii=False))
    if not isinstance(j, list):
        print("translation failed")
        return
    meta = {m["i"]: m for m in j if isinstance(m, dict) and "i" in m}
    posted = False
    for i, x in enumerate(cand):
        m = meta.get(i)
        if not m:
            continue
        if m.get("skip") or m.get("dup"):
            print("skipped:", "dup" if m.get("dup") else "skip", "|", x["sport"], "|", x["title"][:80])
            st["keys"].append(x["key"])
            continue
        if posted or not m.get("title") or not m.get("text"):
            continue
        iran = bool(m.get("iran"))
        if x["sport"] == "iran" and not iran:
            print("skipped: not about iran |", x["title"][:80])
            st["keys"].append(x["key"])
            continue
        funny = x["sport"] == "funny" or bool(m.get("funny"))
        text = str(m["text"])
        if m.get("satire") and "طنز" not in text[:20]:
            text = "(طنز و ساختگی) " + text
        s = m.get("sport") if m.get("sport") in EMO else (x["sport"] if x["sport"] in EMO else "other")
        imgs = x["imgs"]
        if not imgs:
            if x["gn"]:
                imgs = gn_image(x["key"])
            elif x["key"].startswith("http"):
                imgs = page_image(x["key"])
                print("image from page:", len(imgs))
        if not imgs:
            print("no image, next:", x["title"][:80])
            st["keys"].append(x["key"])
            continue
        cap = build(str(m["title"]), text, s, iran, x["src"], funny)
        print(cap)
        print("images:", imgs[:2])
        if DRY or send_post(cap, imgs):
            posted = True
            if not DRY:
                st["keys"].append(x["key"])
                st["titles"].append(str(m["title"]))
    if not posted:
        print("nothing posted this run")
    if not DRY:
        save(st)


main()
