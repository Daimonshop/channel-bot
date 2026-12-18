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
        body = (it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "") + (it.findtext("description") or "")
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
        res.append(dict(i=i, artist=a if b else "", title=b or t,
                        kind="mix" if re.search("میکس|mix", x["title"], re.I) else "song",
                        mellow=bool(re.search("ملایم|آرام|غمگین|احساسی|slow", x["title"], re.I)),
                        iranian=True))
    return res


def classify(items):
    lst = "\n".join(f"{i}. {x['title']}" for i, x in enumerate(items))
    prompt = ("عنوان‌های زیر از سایت‌های موزیک ایرانی است. فقط JSON برگردان: آرایه‌ای از اشیا با کلیدهای "
              "i (شماره), artist (نام خواننده یا دیجی), title (نام آهنگ بدون کلمات دانلود و MP3), "
              "kind (song یا mix؛ mix یعنی ریمیکس یا میکس دی‌جی), mellow (t
