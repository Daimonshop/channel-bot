import os, re, json, html, time, random, subprocess, requests
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, quote

print("start")
H = {"User-Agent": "Mozilla/5.0"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
MAX = 49 * 1024 * 1024
MIN = 1000000
MODEL = "gemini-3.5-flash-lite"
FEEDS = FEEDS = ["https://music-fa.com/feed/", "https://music-fa.com/feed/?paged=2", "https://music-fa.com/feed/?paged=3", "https://mix-music.ir/feed/"]
MP3 = re.compile(r'https?://[^"\'<> ]+?\.mp3', re.I)
BAD_URL = re.compile(r"preview|sample|snippet", re.I)
SKIP = re.compile("قصه|داستان|پادکست|کتاب صوتی|رمان", re.I)
BAD = {}
PROMPT = ("Below are numbered post titles from music websites, in Persian or English. Return ONLY a JSON array. One object per title with keys: i (the number), artist (singer or DJ name, in Persian if the title is Persian, empty string if unknown), title (song name only, without words like download and MP3), kind (the string song or the string mix; mix means a DJ mix or a remix).\n\n")


def host(u):
    return re.sub(r"https?://([^/]+)/?.*", r"\1", u)


def curl_text(u):
    try:
        p = subprocess.run(["curl", "-sL", "-m", "40", "-A", H["User-Agent"], u], capture_output=True, timeout=60)
        return p.stdout.decode("utf-8", "ignore")
    except Exception as e:
        print("curl fail", str(e)[:60])
        return ""


def get_text(u):
    t = ""
    try:
        t = requests.get(u, headers=H, timeout=30).text
    except Exception as e:
        print("get fail", u, str(e)[:60])
    if "<item" not in t and ".mp3" not in t:
        t2 = curl_text(u)
        if t2:
            print("curl used:", u)
            return t2
    return t


def key(u):
    return re.sub(r"[-_ ](128|320)\.mp3$", ".mp3", u)


def save(sent):
    json.dump(sent[-3000:], open("sent.json", "w"))


def sig(artist, title):
    return "t:" + re.sub(r"\W+", "", (artist + title).lower())


def one(v):
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or "").strip()


def clean(s):
    s = str(s or "")
    s = re.sub(r"https?://\S+|www\.\S+", "", s, flags=re.I)
    s = re.sub(r"\b[\w-]+\.(?:com|net|ir|org|info|co|me|tv)\b\S*", "", s, flags=re.I)
    s = re.sub(r"nicmusic|mix-music|musicrooz|musics-fa|music-fa|musicsfa|nex1music|house-mixes|archive\.org", "", s, flags=re.I)
    s = re.sub(r"\(\s*\)|\[\s*\]", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" -–|")


def lic_label(u):
    m = re.search(r"licenses/([a-z\-]+)/([\d.]+)", u or "")
    if m:
        return "CC " + m.group(1).upper() + " " + m.group(2)
    if "zero" in (u or "") or "publicdomain" in (u or ""):
        return "CC0"
    return "CC"


def mp3s_of(text):
    return [u for u in dict.fromkeys(MP3.findall(text)) if not BAD_URL.search(u)]


def fetch(url, referer):
    try:
        n = 0
        with requests.get(url, headers=dict(H, Referer=referer), stream=True, timeout=(15, 60)) as r:
            r.raise_for_status()
            with open("/tmp/a.mp3", "wb") as f:
                for c in r.iter_content(1 << 16):
                    n += len(c)
                    if n > MAX:
                        print("too big")
                        return False
                    f.write(c)
        return True
    except Exception as e:
        print("download fail, trying curl:", str(e)[:60])
    try:
        subprocess.run(["curl", "-sL", "-m", "150", "-A", H["User-Agent"], "-e", referer, "-o", "/tmp/a.mp3", url], timeout=170)
        n = os.path.getsize("/tmp/a.mp3")
        return MIN <= n <= MAX
    except Exception as e:
        print("curl download fail", str(e)[:60])
        return False


def upload(cap, title, artist):
    with open("/tmp/a.mp3", "rb") as f:
        r = requests.post("https://api.telegram.org/bot" + TOKEN + "/sendAudio", data={"chat_id": CHAT, "caption": cap, "title": title, "performer": artist}, files={"audio": f}, timeout=300)
    print("telegram:", r.status_code, r.text[:200])
    return r.ok


def archive_docs():
    q = "collection:netlabels AND mediatype:audio AND licenseurl:(*creativecommons.org*)"
    for page in (random.randint(1, 40), 1):
        r = requests.get("https://archive.org/advancedsearch.php", params={"q": q, "fl[]": ["identifier", "title", "creator", "licenseurl"], "rows": 40, "page": page, "sort[]": "downloads desc", "output": "json"}, headers=H, timeout=40)
        docs = r.json()["response"]["docs"]
        if docs:
            return docs
    return []


def archive_post(sent):
    try:
        docs = archive_docs()
    except Exception as e:
        print("archive failed", e)
        return False
    random.shuffle(docs)
    tries = 0
    for d in docs:
        ident = d["identifier"]
        if "ia:" + ident in sent:
            continue
        tries += 1
        if tries > 6:
            break
        try:
            files = requests.get("https://archive.org/metadata/" + ident, headers=H, timeout=40).json().get("files", [])
        except Exception as e:
            print("archive meta failed", e)
            continue
        mp3s = []
        for f in files:
            try:
                size = int(f.get("size", 0))
            except Exception:
                size = 0
            if f.get("name", "").lower().endswith(".mp3") and MIN < size <= MAX:
                mp3s.append(f)
        if not mp3s:
            continue
        f = random.choice(mp3s)
        url = "https://archive.org/download/" + ident + "/" + quote(f["name"])
        title = clean(one(f.get("title")) or one(d.get("title")))
        artist = clean(one(f.get("artist")) or one(f.get("creator")) or one(d.get("creator")))
        lic = lic_label(one(d.get("licenseurl")))
        print("[archive]", artist, "-", title, "|", lic, "|", url)
        if DRY:
            return False
        if not fetch(url, "https://archive.org/"):
            continue
        name = (artist + " - " if artist else "") + title
        cap = "🎵 " + name + "\n\n#آهنگ_خارجی\nمجوز: " + lic + "\n" + CHAT
        if upload(cap, title, artist):
            sent.append("ia:" + ident)
            save(sent)
            return True
    return False


def tag(b, name):
    m = re.search("<" + name + r"[^>]*>(.*?)</" + name + ">", b, re.S)
    if not m:
        return ""
    return re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip()


def from_feed(u):
    text = get_text(u)
    root = re.match(r"https?://[^/]+/", u).group(0)
    out = []
    for b in re.findall(r"<item[ >].*?</item>", text, re.S):
        try:
            d = parsedate_to_datetime(tag(b, "pubDate")).timestamp()
        except Exception:
            d = 0
        out.append(dict(title=html.unescape(tag(b, "title")), link=tag(b, "link") or root, date=d, mp3s=mp3s_of(html.unescape(b))))
    if not out:
        for m in mp3s_of(html.unescape(text))[:20]:
            name = unquote(m.split("/")[-1])[:-4].replace("_", " ")
            out.append(dict(title=name, link=root, date=0, mp3s=[m]))
        print("html mode:", u, len(out))
    return out


def fallback(items):
    res = []
    for i, x in enumerate(items):
        t = re.sub("دانلود|آهنگ|جدید|MP3", "", x["title"]).strip(" -/")
        a, _, b = t.partition(" - ")
        mix = bool(re.search("میکس|mix|ریمیکس", x["title"], re.I))
        res.append(dict(i=i, artist=a if b else "", title=b or t, kind="mix" if mix else "song"))
    return res


def classify(items):
    lst = "\n".join(str(i) + ". " + x["title"] for i, x in enumerate(items))
    url = "https://generativelanguage.googleapis.com/v1beta/models/" + MODEL + ":generateContent"
    for attempt in range(4):
        try:
            r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": [{"text": PROMPT + lst}]}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=60)
            print("gemini status:", r.status_code)
            if r.status_code == 200:
                return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            print(r.text[:150])
        except Exception as e:
            print("gemini error:", e)
        time.sleep(15 * (attempt + 1))
    print("gemini gave up, using fallback")
    return fallback(items)


def head(u, referer):
    h = host(u)
    if BAD.get(h, 0) >= 2:
        return 0, 0
    try:
        r = requests.head(u, headers=dict(H, Referer=referer), allow_redirects=True, timeout=15)
        s = int(r.headers.get("content-length", 0))
        if r.status_code == 200 and s:
            return 200, s
    except Exception as e:
        print("   head fail", str(e)[:50])
    try:
        p = subprocess.run(["curl", "-sIL", "-m", "20", "-A", H["User-Agent"], "-e", referer, u], capture_output=True, timeout=40)
        t = p.stdout.decode("utf-8", "ignore")
        code = re.findall(r"HTTP/[\d.]+ (\d+)", t)
        sizes = re.findall(r"(?im)^content-length:\s*(\d+)", t)
        if code and code[-1] == "200" and sizes:
            return 200, int(sizes[-1])
    except Exception as e:
        print("   curl head fail", str(e)[:50])
    BAD[h] = BAD.get(h, 0) + 1
    return 0, 0


def pick(x):
    ref = x["link"] or "https://google.com"
    for u in sorted(x["mp3s"], key=lambda u: ("320" in u, u)):
        code, s = head(u, ref)
        print("   check", code, s, u)
        if code == 200 and MIN <= s <= MAX:
            return u, s
    return None, 0


def send(x, m, url):
    if not fetch(url, x["link"] or "https://google.com"):
        return False
    title = clean(m["title"])
    artist = clean(m["artist"])
    name = (artist + " - " if artist else "") + title
    tag_ = "#ریمیکس" if m.get("kind") == "mix" else "#آهنگ_جدید"
    return upload("🎵 " + name + "\n\n" + tag_ + "\n" + CHAT, title, artist)


def main():
    sent = json.load(open("sent.json")) if os.path.exists("sent.json") else []
    if DRY or random.random() < 0.3:
        if archive_post(sent):
            return
    items = []
    for f in FEEDS:
        try:
            got = from_feed(f)
            print("feed", f, len(got))
            items += got
        except Exception as e:
            print("feed failed", f, e)
    items = [x for x in items if not SKIP.search(x["title"])]
    items.sort(key=lambda x: -x["date"])
    top = items[:30]
    top += [x for x in items[30:] if x["date"] == 0][:10]
    for x in top:
        if not x["mp3s"] and x["link"]:
            x["mp3s"] = mp3s_of(get_text(x["link"]))
    top = [x for x in top if x["mp3s"] and key(x["mp3s"][0]) not in sent]
    print("candidates:", len(top))
    if not top:
        return
    meta = {m["i"]: m for m in classify(top)}
    order = list(range(len(top)))
    random.shuffle(order)
    for i in order:
        x = top[i]
        m = meta.get(i)
        if not m:
            continue
        sg = sig(clean(m["artist"]), clean(m["title"]))
        if sg in sent:
            print("duplicate song, skip:", sg)
            continue
        u, s = pick(x)
        if not u:
            continue
        d = datetime.fromtimestamp(x["date"]).strftime("%Y-%m-%d") if x["date"] else "unknown"
        print("[song]", m.get("kind"), m["artist"], "-", m["title"], "|", d, "|", round(s / 1e6, 1), "MB |", u)
        if not DRY and send(x, m, u):
            sent.append(key(x["mp3s"][0]))
            sent.append(sg)
            save(sent)
            return
        if DRY:
            return
    print("nothing found")


main()
