import os, re, json, html, requests
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

print("start")
H = {"User-Agent": "Mozilla/5.0"}
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT = os.environ["CHANNEL_ID"]
GKEY = os.environ["GEMINI_KEY"]
DRY = os.environ.get("DRY_RUN") == "true"
MAX = 49 * 1024 * 1024
MODEL = "gemini-3.5-flash-lite"
FEEDS = ["https://nicmusic.net/feed/", "https://mix-music.ir/feed/"]
MP3 = re.compile(r'https?://[^"\'<> ]+?\.mp3', re.I)
PROMPT = ("Below are numbered post titles from Iranian music websites, in Persian. Return ONLY a JSON array. One object per title with keys: i (the number), artist (singer or DJ name in Persian, empty string if unknown), title (song name only, without words like download and MP3), kind (the string song or the string mix; mix means a DJ mix or a remix), mellow (true if calm, slow, soft or emotional), iranian (true if Iranian or Persian-language).\n\n")


def get(u):
    return requests.get(u, headers=H, timeout=30)


def key(u):
    return re.sub(r"[-_ ](128|320)\.mp3$", ".mp3", u)


def from_feed(u):
    out = []
    for it in ET.fromstring(get(u).content).iter("item"):
        try:
            d = parsedate_to_datetime(it.findtext("pubDate")).timestamp()
        except Exception:
            d = 0
        b = (it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "") + (it.findtext("description") or "")
        out.append(dict(title=html.unescape(it.findtext("title") or "").strip(), link=it.findtext("link") or "", date=d, mp3s=list(dict.fromkeys(MP3.findall(b)))))
    return out


def from_rooz():
    out = []
    for u in dict.fromkeys(MP3.findall(get("https://musicrooz.com/").text)):
        out.append(dict(title=unquote(u.split("/")[-1])[:-4], link="https://musicrooz.com/", date=0, mp3s=[u]))
    return out


def fallback(items):
    res = []
    for i, x in enumerate(items):
        t = re.sub("دانلود|آهنگ|جدید|MP3", "", x["title"]).strip(" -/")
        a, _, b = t.partition(" - ")
        mix = bool(re.search("میکس|mix", x["title"], re.I))
        soft = bool(re.search("ملایم|آرام|غمگین|احساسی|slow", x["title"], re.I))
        res.append(dict(i=i, artist=a if b else "", title=b or t, kind="mix" if mix else "song", mellow=soft, iranian=True))
    return res


def classify(items):
    lst = "\n".join(str(i) + ". " + x["title"] for i, x in enumerate(items))
    url = "https://generativelanguage.googleapis.com/v1beta/models/" + MODEL + ":generateContent"
    try:
        r = requests.post(url, headers={"x-goog-api-key": GKEY}, json={"contents": [{"parts": [{"text": PROMPT + lst}]}], "generationConfig": {"responseMimeType": "application/json"}}, timeout=60)
        print("gemini status:", r.status_code, r.text[:200])
        return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as e:
        print("gemini failed:", e)
        return fallback(items)


def pick(x):
    hd = dict(H, Referer=x["link"] or "https://google.com")
    for u in sorted(x["mp3s"], key=lambda u: ("320" in u, u)):
        try:
            r = requests.head(u, headers=hd, allow_redirects=True, timeout=30)
            s = int(r.headers.get("content-length", 0))
            print("   check", r.status_code, s, u)
            if r.status_code == 200 and s <= MAX:
                return u, s
        except Exception as e:
            print("   head fail", e)
    return None, 0


def send(x, m, url, mix):
    hd = dict(H, Referer=x["link"] or "https://google.com")
    n = 0
    with requests.get(url, headers=hd, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open("/tmp/a.mp3", "wb") as f:
            for c in r.iter_content(1 << 16):
                n += len(c)
                if n > MAX:
                    return False
                f.write(c)
    tag = "#میکس_ملایم" if mix else "#آهنگ_جدید"
    cap = "🎵 " + m["artist"] + " - " + m["title"] + "\n\n" + tag + "\n" + CHAT
    with open("/tmp/a.mp3", "rb") as f:
        r = requests.post("https://api.telegram.org/bot" + TOKEN + "/sendAudio", data={"chat_id": CHAT, "caption": cap, "title": m["title"], "performer": m["artist"]}, files={"audio": f}, timeout=300)
    print("telegram:", r.status_code, r.text[:200])
    return r.ok


def main():
    sent = json.load(open("sent.json")) if os.path.exists("sent.json") else []
    items = []
    for f in FEEDS:
        try:
            items += from_feed(f)
        except Exception as e:
            print("feed failed", f, e)
    try:
        items += from_rooz()
    except Exception as e:
        print("rooz failed", e)
    items.sort(key=lambda x: -x["date"])
    top = items[:24] + [x for x in items if x["date"] == 0][:6]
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
            u, s = pick(x)
            if u:
                want[slot] = (x, m, u, s)
    for slot, v in want.items():
        if not v:
            print(slot, ": nothing found")
            continue
        x, m, u, s = v
        d = datetime.fromtimestamp(x["date"]).strftime("%Y-%m-%d") if x["date"] else "unknown"
        print("[" + slot + "]", m["artist"], "-", m["title"], "|", d, "|", round(s / 1e6, 1), "MB |", u)
        if not DRY and send(x, m, u, slot == "mix"):
            sent.append(key(x["mp3s"][0]))
    if not DRY:
        json.dump(sent[-500:], open("sent.json", "w"))


main()
