import os, re, json, html, requests
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

H = {"User-Agent": "Mozilla/5.0"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
MAX = 49 * 1024 * 1024
SENT_FILE = "sent.json"
FEEDS = ["https://nicmusic.net/feed/", "https://mix-music.ir/feed/"]
MP3 = re.compile(r'https?://[^"\'<> ]+?\.mp3', re.I)

PROMPT = (
    "Below are numbered post titles from Iranian music websites, in Persian. "
    "Return ONLY a JSON array. One object per title with these keys: "
    "i (the number), "
    "artist (singer or DJ name, in Persian, empty string if unknown), "
    "title (song name only, without words like download and MP3), "
    "kind (the string song or the string mix; mix means a DJ mix or a remix), "
    "mellow (true if it is calm, slow, soft or emotional), "
    "iranian (true if it is an Iranian or Persian-language track).\n\n"
)


def get(url):
    return requests.get(url, headers=H, timeout=30)


def from_feed(url):
    out = []
    root = ET.fromstring(get(url).content)
    for it in root.iter("item"):
        try:
            date = parsedate_to_datetime(it.findtext("pubDate")).timestamp()
        except Exception:
            date = 0
        body = (it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        body += (it.findtext("description") or "")
        out.append(dict(
            title=html.unescape(it.findtext("title") or "").strip(),
            link=it.findtext("link") or "",
            date=date,
            mp3s=list(dict.fromkeys(MP3.findall(body))),
        ))
    return out


def from_musicrooz():
    out = []
    for u in dict.fromkeys(MP3.findall(get("https://musicrooz.com/").text)):
        name = unquote(u.split("/")[-1])[:-4].replace("_", " ")
        out.append(dict(title=name, link="https://musicrooz.com/", date=0, mp3s=[u]))
    return out


def fallback(items):
    res = []
    for i, x in enumerate(items):
        t = re.sub(r"دانلود|آهنگ|جدید|MP3|ریمیکس", "", x["title"]).strip(" -/")
        a, _, b = t.partition(" - ")
        is_mix = bool(re.search("میکس|mix", x["title"], re.I))
        is_soft = bool(re.search("ملایم|آرام|غمگین|احساسی|slow", x["title"], re.I))
        res.append(dict(i=i, artist=a if b else "", title=b or t,
                        kind="mix" if is_mix else "song",
                        mellow=is_soft, iranian=True))
    return res


def classify(items):
    lst = "\n".join(str(i) + ". " + x["title"] for i, x in enumerate(items))
    prompt = PROMPT + lst
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    try:
        r = requests.post(
            url,
            headers={"x-goog-api-key": GKEY},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}},
            timeout=60)
        print("gemini status:", r.status_code, r.text[:300])
        return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as e:
        print("gemini failed, using fallback:", e)
        return fallback(items)


def pick_mp3(item):
    hdr = dict(H, Referer=item["link"] or "https://google.com")
    for u in sorted(item["mp3s"], key=lambda u: ("320" in u, u)):
        try:
            r = requests.head(u, headers=hdr, allow_redirects=True, timeout=30)
            size = int(r.headers.get("content-length", 0))
            print("   check", r.status_code, size, u)
            if r.status_code == 200 and size <= MAX:
                return u, size
        except Exception as e:
            print("   head fail", e)
    return None, 0


def key(u):
    return re.sub(r"[-_ ](128|320)\.mp3$", ".mp3", u)


def send(item, meta, url, mix):
    hdr = dict(H, Referer=item["link"] or "https://google.com")
    path = "/tmp/a.mp3"
    size = 0
    with requests.get(url, headers=hdr, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                size += len(chunk)
                if size > MAX:
                    print("too big")
                    return False
                f.write(chunk)
    tag = "#میکس_ملایم" if mix else "#آهنگ_جدید"
    caption = "🎵 " + meta["artist"] + " - " + meta["title"] + "\n\n" + tag + "\n" + CHAT
    with open(path, "rb") as f:
        r = requests.post(
            "https://api.telegram.org/bot" + TOKEN + "/sendAudio",
            data={"chat_id": CHAT, "caption": caption,
                  "title": meta["title"], "performer": meta["artist"]},
            files={"audio": f}, timeout=300)
    print("telegram:", r.status_code, r.text[:200])
    return r.ok


def main():
    sent = json.load(open(SENT_FILE)) if os.path.exists(SENT_FILE) else []
    items = []
    for f in FEEDS:
        try:
            items += from_feed(f)
        except Exception as e:
            print("feed failed", f, e)
    try:
        items += from_musicrooz()
    except Exception as e:
        print("musicrooz failed", e)

    items.sort(key=lambda x: -x["date"])
    top = items[:14] + [x for x in items if x["date"] == 0][:6]
    for x in top:
        if not x["mp3s"] and x["link"]:
            try:
                x["mp3s"] = list(dict.fromkeys(MP3.findall(get(x["link"]).text)))
            except Exception:
                pass
    top = [x for x in top if x["mp3s"] and key(x["mp3s"][0]) not in sent]
    print("candidates:", len(top))
    if not top:
        return

    meta = {m["i"]: m for m in classify(top)}
    want = {"song": None, "mix": None}
    for i, x in enumerate(top):
        m = meta.get(i)
        if not m or not m.get("iranian", True):
            continue
        slot = "mix" if m.get("kind") == "mix" else "song"
        if slot == "mix" and not m.get("mellow"):
            continue
        if want[slot] is None:
            url, size = pick_mp3(x)
            if url:
                want[slot] = (x, m, url, size)

    for slot, v in want.items():
        if not v:
            print(slot, ": nothing found")
            continue
        x, m, url, size = v
        when = "unknown"
        if x["date"]:
            when = datetime.fromtimestamp(x["date"]).strftime("%Y-%m-%d")
        print("[" + slot + "]", m["artist"], "-", m["title"], "| date:", when, "|", round(size / 1e6, 1), "MB |", url)
        if not DRY and send(x, m, url, slot == "mix"):
            sent.append(key(x["mp3s"][0]))
    if not DRY:
        json.dump(sent[-500:], open(SENT_FILE, "w"))


main()
