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
MODEL = "gemini-3.5-flash-lite"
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
