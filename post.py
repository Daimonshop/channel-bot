import os, re, json, html, time, requests
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

print("start")
H = {"User-Agent": "Mozilla/5.0"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
for n_, v_ in (("TELEGRAM_TOKEN", TOKEN), ("CHANNEL_ID", CHAT), ("GEMINI_KEY", GKEY)):
    if not v_:
        print("MISSING SECRET:", n_)
MODEL = "gemini-3.5-flash-lite"
ITEMS = 8
PER_POST = 4
HIST = "news_sent.json"
IR = timezone(timedelta(hours=3, minutes=30))
BBC = "https://feeds.bbci.co.uk/sport/"
SKY = "https://www.skysports.com/rss/"
GN = "https://news.google.com/rss/search?hl=en-US&gl=US&ceid=US:en&q="
GNF = "https://news.google.com/rss/search?hl=fa&gl=US&ceid=US:fa&q="
ESPN = "https://site.api.espn.com/apis/site/v2/sports/"
RSS = [
    ("iran", "Google News", GN + quote("Iran national football team when:3d")),
    ("iran", "Google News", GN + quote("Team Melli football when:3d")),
    ("iran", "Google News", GN + quote("Iran volleyball OR Iran wrestling OR Iran basketball when:4d")),
    ("iran", "Google News", GNF + quote("تیم ملی فوتبال ایران when:3d")),
    ("iran", "Google News", GNF + quote("لیگ برتر ایران پرسپولیس استقلال when:3d")),
    ("iran", "Google News", GNF + quote("والیبال ایران when:4d")),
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
PROMPT = ("You are a Persian sports journalist. Below is a JSON list of sports news items, in English or Persian. For each item write an ORIGINAL news post in fluent Persian (Farsi): do not copy sentences, rephrase everything in your own words. Use ONLY facts present in the item; if only a headline is given, write two faithful sentences and invent nothing. Write player, team and league names in their common Persian spellings. Keep numbers, dates and scores exact. Each item has a group field; for items in group iran, set skip to true if the item is about politics, war, sanctions or anything other than sport. Return ONLY a JSON array with one object per item: i (the number), skip (true if it is not real sports news, for example a quiz, advert, podcast, betting tip, politics or live blog placeholder), sport (one of football, tennis, basketball, volleyball, other), iran (true if the news is about an Iranian team, an Iranian athlete, the Iranian national team or the Iranian league), title (short Persian headline, at most 12 words), text (4 or 5 Persian sentences when the item has enough detail, otherwise fewer).\n\n")


def gemini(prompt):
    url = "https://generativelanguage.googleapis.com/v1beta/models/" + MODEL + ":generateContent"
    for attempt in range(4):
        try:
            r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=90)
            print("gemini status:", r.status_code)
            if r.status_code == 200:
                return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            print(r.text[:300])
            if r.status_code in (400, 401, 403):
                break
        except Exception as e:
            print("gemini error:", str(e)[:100])
        time.sleep(10 * (attempt + 1))
    return None


def tg(text):
    r = requests.post("https://api.telegram.org/bot" + TOKEN + "/sendMessage", data={"chat_id": CHAT, "text": text[:4000], "disable_web_page_preview": "true"}, timeout=60)
    print("telegram:", r.status_code, r.text[:120])
    return r.ok


def tag(b, n):
    m = re.search("<" + n + r"[^>]*>(.*?)</" + n + ">", b, re.S)
    return re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip() if m else ""


def strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def rss_items(sport, src, url):
    text = requests.get(url, headers=H, timeout=30).text
    out = []
    for b in re.findall(r"<item[ >].*?</item>", text, re.S):
        title = strip(tag(b, "title"))
        desc = strip(tag(b, "description"))
        s = src
        if src == "Google News":
            t, _, p = title.rpartition(" - ")
            if t:
                title, s = t, p
            desc = ""
        try:
            ts = parsedate_to_datetime(tag(b, "pubDate")).timestamp()
        except Exception:
            ts = 0
        out.append(dict(sport=sport, src=s, title=title, desc=desc, key=tag(b, "link") or title, ts=ts))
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
        out.append(dict(sport=sport, src="ESPN", title=strip(a.get("headline")), desc=strip(a.get("description")), key=link or a.get("headline", ""), ts=ts))
    return out


def collect():
    items = []
    for s, src, u in RSS:
        try:
            got = rss_items(s, src, u)
            print("rss", src, s, len(got))
            items += got
        except Exception as e:
            print("rss fail", src, s, str(e)[:60])
    for s, p in ESPN_NEWS:
        try:
            got = espn_items(s, p)
            print("espn", p, len(got))
            items += got
        except Exception as e:
            print("espn fail", p, str(e)[:60])
    return items


def select(items, hist):
    now = datetime.now(timezone.utc).timestamp()
    seen = set()
    fresh = []
    for x in items:
        t = re.sub(r"\W+", "", x["title"].lower())[:50]
        if not t or x["key"] in hist or t in seen or (x["ts"] and now - x["ts"] > 72 * 3600):
            continue
        seen.add(t)
        fresh.append(x)
    fresh.sort(key=lambda x: -x["ts"])
    quota = {"iran": 3, "football": 2, "tennis": 1, "basketball": 1, "volleyball": 1, "other": 1}
    picked = []
    for s, n in quota.items():
        picked += [x for x in fresh if x["sport"] == s][:n]
    for x in fresh:
        if len(picked) >= ITEMS + 2:
            break
        if x not in picked:
            picked.append(x)
    return picked[:ITEMS + 2]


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
                    out.append(dict(league=name, t=t, home=h, away=w))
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
    hist = json.load(open(HIST)) if os.path.exists(HIST) else []
    now = datetime.now(IR)
    h = datetime.now(timezone.utc).hour
    k = 1 if DRY else (0 if 3 <= h <= 6 else 1 if 15 <= h <= 18 else None)
    if k is not None:
        fx = fixtures(now + timedelta(days=k))
        if fx:
            msg = fix_msg(fx, "امروز" if k == 0 else "فردا")
            print(msg)
            if not DRY:
                tg(msg)
    pick = select(collect(), set(hist))
    print("picked:", len(pick))
    if not pick:
        return
    data = [dict(i=i, group=x["sport"], summary=x["desc"][:700], title=x["title"]) for i, x in enumerate(pick)]
    j = gemini(PROMPT + json.dumps(data, ensure_ascii=False))
    if not isinstance(j, list):
        print("translation failed")
        return
    meta = {m["i"]: m for m in j if isinstance(m, dict) and "i" in m}
    blocks = []
    skipped = []
    for i, x in enumerate(pick):
        m = meta.get(i)
        if not m or m.get("skip") or not m.get("title") or not m.get("text"):
            skipped.append(x["key"])
            print("skipped:", x["sport"], "|", x["title"][:90])
            continue
        if len(blocks) >= ITEMS:
            break
        s = m.get("sport") if m.get("sport") in EMO else (x["sport"] if x["sport"] in EMO else "other")
        iran = x["sport"] == "iran" or bool(m.get("iran"))
        body = ("🇮🇷" if iran else "") + EMO[s] + " " + str(m["title"]) + "\n" + str(m["text"]) + "\n(منبع: " + x["src"] + ")"
        blocks.append((s, iran, body, x))
    for n in range(0, len(blocks), PER_POST):
        chunk = blocks[n:n + PER_POST]
        lines = ["🗞 اخبار ورزشی | " + now.strftime("%H:%M"), ""]
        for s, iran, body, x in chunk:
            lines += [body, ""]
        tags = [TAG[s] for s, _, _, _ in chunk]
        if any(iran for _, iran, _, _ in chunk):
            tags.append("#ورزش_ایران")
        lines += [" ".join(dict.fromkeys(tags)) + " #ورزشی", CHAT]
        msg = "\n".join(lines)
        print(msg)
        if not DRY and tg(msg):
            hist += [x["key"] for _, _, _, x in chunk]
    if not DRY:
        hist += skipped
        json.dump(hist[-2000:], open(HIST, "w"))


main()
