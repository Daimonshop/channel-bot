import os
import re
import json
import html
import time
import requests
import xml.etree.ElementTree as ET

from io import BytesIO
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlparse
from PIL import Image

# ==================================================
# 1. SETTINGS
# ==================================================

print("START: 1XBET PERSIAN NEWS BOT", flush=True)

PROMO_URL = "https://refpa-78460.com/L?tag=d_982795m_1599c_&site=982795&ad=1599"
PROMO_BUTTON = "🔗 ورود به وب‌سایت 1xBet"

TOKEN = os.getenv("TELEGRAM_TOKEN", "")
CHANNEL = os.getenv("CHANNEL_ID", "")
GEMINI_KEY = os.getenv("GEMINI_KEY", "")

DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"

API = f"https://api.telegram.org/bot{TOKEN}/"
HISTORY_FILE = "news_sent.json"
IRAN_TIME = timezone(timedelta(hours=3, minutes=30))

USER_AGENT = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
}

MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]

# ==================================================
# 2. NEWS SOURCES (منابع بیشتر و بهتر)
# ==================================================

SEARCHES = [
    ('"1xBet" (sponsorship OR partnership OR announces OR deal OR launch OR charity) when:14d', "en-US", "US", "US:en"),
    ('"1xBet" when:7d', "en-US", "US", "US:en"),
    ('site:yogonet.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:igamingbusiness.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:focusgn.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:sbcnews.co.uk "1xBet" when:14d', "en-US", "GB", "GB:en"),
    ('site:calvinayre.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:gamblinginsider.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:igamingtoday.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('"1xBet" новости (партнерство OR спонсор OR запуск OR акция) when:14d', "ru", "RU", "RU:ru"),
    ('"1xBet" новости when:7d', "ru", "RU", "RU:ru"),
    ('"1xBet" noticias when:14d', "es", "ES", "ES:es"),
    ('"1xBet" notícias when:14d', "pt-BR", "BR", "BR:pt"),
    ('"1xBet" actualités when:14d', "fr", "FR", "FR:fr"),
]

def rss_url(query, hl, gl, ceid):
    return (
        "https://news.google.com/rss/search?q="
        + quote(query)
        + "&hl=" + hl
        + "&gl=" + gl
        + "&ceid=" + ceid
    )

# ==================================================
# 3. HISTORY
# ==================================================

def load_history():
    data = {"keys": [], "titles": []}
    if not os.path.exists(HISTORY_FILE):
        return data
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            old = json.load(f)
        if isinstance(old, list):
            data["keys"] = old
        elif isinstance(old, dict):
            data["keys"] = old.get("keys", [])
            data["titles"] = old.get("titles", [])
    except Exception as e:
        print("History error:", str(e)[:150])
    return data


def save_history(data):
    data["keys"] = data["keys"][-3000:]
    data["titles"] = data["titles"][-300:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def normalize_title(value):
    value = (value or "").lower()
    value = re.sub(r"[^\w]", "", value)
    return value[:100]


# ==================================================
# 4. RSS
# ==================================================

def clean_text(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def xml_value(item, name):
    for child in item:
        if child.tag.split("}")[-1] == name:
            return child.text or ""
    return ""


def extract_rss_images(item):
    images = []
    for element in item.iter():
        name = element.tag.split("}")[-1].lower()
        if name in ("thumbnail", "content", "enclosure"):
            url = element.attrib.get("url", "")
            if url:
                images.append(url)
    description = xml_value(item, "description")
    for match in re.findall(r'<img[^>]+src=["\']([^"\']+)', description, re.I):
        images.append(html.unescape(match))
    return list(dict.fromkeys(images))


def collect_news():
    articles = []
    now = datetime.now(timezone.utc)

    for query, hl, gl, ceid in SEARCHES:
        url = rss_url(query, hl, gl, ceid)
        try:
            response = requests.get(url, headers=USER_AGENT, timeout=30)
            response.raise_for_status()
            root = ET.fromstring(response.content)
            entries = root.findall(".//item")
            print("RSS:", hl, "→", len(entries), flush=True)

            for item in entries:
                title = clean_text(xml_value(item, "title"))
                description = clean_text(xml_value(item, "description"))
                link = xml_value(item, "link").strip()
                if not title or not link:
                    continue

                combined = title + " " + description + " " + link
                if not re.search(r"1\s*x\s*bet|1xbet", combined, re.I):
                    continue

                date_raw = xml_value(item, "pubDate")
                try:
                    published = parsedate_to_datetime(date_raw)
                    if published.tzinfo is None:
                        published = published.replace(tzinfo=timezone.utc)
                    published = published.astimezone(timezone.utc)
                    if (now - published).total_seconds() > 14 * 86400:
                        continue
                except:
                    published = now

                articles.append({
                    "title": title,
                    "description": description[:1800],
                    "link": link,
                    "date": published.isoformat(),
                    "images": extract_rss_images(item)
                })
        except Exception as e:
            print("RSS FAILED:", hl, str(e)[:100], flush=True)

    unique = {a["link"]: a for a in articles}
    result = list(unique.values())
    result.sort(key=lambda x: x["date"], reverse=True)
    print("TOTAL UNIQUE NEWS:", len(result), flush=True)
    return result


# ==================================================
# 5. GEMINI
# ==================================================

PROMPT = """
You are a professional news editor for 1xBet.

Only accept REAL company news: partnerships, sponsorships, official announcements, charity, awards, product launches, business deals.

REJECT: predictions, tips, odds, promotions, freebet, how-to guides, app download guides, reviews.

Translate to natural Persian.
Write 3-5 sentences.
Brand name must be exactly "1xBet".
Do not mention source.

Return ONLY JSON array with: i, skip, dup, title, text
"""


def gemini(prompt, max_attempts=4):
    for attempt in range(1, max_attempts + 1):
        print(f"GEMINI ATTEMPT {attempt}/{max_attempts}", flush=True)
        for model in MODELS:
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                response = requests.post(
                    endpoint,
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0.2
                        }
                    },
                    timeout=120
                )
                print("GEMINI:", model, response.status_code, flush=True)
                if response.status_code != 200:
                    print(response.text[:200])
                    continue
                text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
                text = re.sub(r"^```(?:json)?\s*", "", text.strip())
                text = re.sub(r"\s*```$", "", text)
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return parsed
            except Exception as e:
                print("GEMINI ERROR:", model, str(e)[:150], flush=True)
        if attempt < max_attempts:
            time.sleep(10)
    return None


# ==================================================
# 6. IMAGE (نرم‌تر + لاگ بهتر)
# ==================================================

def valid_url(url):
    return url and urlparse(url).scheme in ("http", "https")


def get_page_images(article_url):
    images = []
    try:
        r = requests.get(article_url, headers=USER_AGENT, timeout=28, allow_redirects=True)
        r.raise_for_status()
        page = r.text[:1100000]

        patterns = [
            r'property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            r'content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
            r'content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image["\']',
            r'og:image:secure_url["\'][^>]+content=["\']([^"\']+)',
            r'<img[^>]+(?:src|data-src)=["\']([^"\']+\.(?:jpg|jpeg|png|webp)[^"\']*)["\']',
        ]
        for p in patterns:
            for m in re.findall(p, page, re.I):
                images.append(urljoin(r.url, html.unescape(m.strip().split()[0])))
    except Exception as e:
        print("Page image error:", str(e)[:80])
    return list(dict.fromkeys(images))


def is_bad_url(url):
    u = url.lower()
    bad = ["logo", "icon", "favicon", "avatar", "pixel", "1x1", "sprite",
           "google", "gstatic", "googleusercontent", "lh3.google", "ytimg", "emoji"]
    return any(b in u for b in bad) or u.endswith((".svg", ".gif", ".ico"))


def make_jpeg(url, referer):
    try:
        r = requests.get(url, headers={**USER_AGENT, "Referer": referer}, timeout=30)
        r.raise_for_status()
        if len(r.content) < 6000 or len(r.content) > 14*1024*1024:
            return None

        img = Image.open(BytesIO(r.content)).convert("RGB")
        w, h = img.size
        if w < 350 or h < 220:          # نرم‌تر شد
            print(f"  → too small {w}x{h}")
            return None

        img.thumbnail((2100, 2100), Image.Resampling.LANCZOS)
        out = BytesIO()
        img.save(out, format="JPEG", quality=85, optimize=True)
        out.seek(0)
        return out
    except Exception as e:
        print(f"  → download fail: {str(e)[:50]}")
        return None


def get_article_photo(article):
    urls = list(article.get("images") or [])
    urls += get_page_images(article["link"])
    urls = list(dict.fromkeys(urls))

    print(f"Trying {len(urls)} images for: {article['title'][:45]}")

    for url in urls:
        if not valid_url(url) or is_bad_url(url):
            continue
        print(f"  testing: {url[:70]}")
        photo = make_jpeg(url, article["link"])
        if photo:
            print("  >>> PHOTO OK")
            return photo
    print("  >>> NO GOOD PHOTO")
    return None


# ==================================================
# 7. TELEGRAM
# ==================================================

def build_caption(title, body):
    footer = (
        "\n\nبرای ثبت نام وارد شوید\n\n"
        "🔞 فقط برای افراد ۱۸ سال به بالا و در مناطق مجاز.\n"
        "#1xBet #اخبار"
    )
    header = "📰 " + title.strip()
    body = body.strip()
    max_len = 1010 - len(header) - len(footer)
    if len(body) > max_len:
        body = body[:max_len-1].rsplit(" ", 1)[0] + "…"
    return header + "\n\n" + body + footer


def send_post(photo, title, body):
    keyboard = {"inline_keyboard": [[{"text": PROMO_BUTTON, "url": PROMO_URL}]]}
    caption = build_caption(title, body)
    r = requests.post(
        API + "sendPhoto",
        data={
            "chat_id": CHANNEL,
            "caption": caption,
            "reply_markup": json.dumps(keyboard, ensure_ascii=False)
        },
        files={"photo": ("news.jpg", photo, "image/jpeg")},
        timeout=120
    )
    print("TELEGRAM:", r.status_code, r.text[:300], flush=True)
    return r.ok and r.json().get("ok") is True


# ==================================================
# 8. MAIN
# ==================================================

def main():
    if not TOKEN or not CHANNEL or not GEMINI_KEY:
        raise RuntimeError("Missing TELEGRAM_TOKEN / CHANNEL_ID / GEMINI_KEY")

    history = load_history()
    print("TEHRAN TIME:", datetime.now(IRAN_TIME).strftime("%Y-%m-%d %H:%M"), flush=True)
    print("DRY RUN:", DRY_RUN)

    articles = collect_news()

    old_keys = set(history["keys"])
    old_titles = {normalize_title(t) for t in history["titles"]}

    candidates = []
    for a in articles:
        if a["link"] in old_keys:
            continue
        if normalize_title(a["title"]) in old_titles:
            continue
        candidates.append(a)

    candidates = candidates[:35]
    print("NEW CANDIDATES:", len(candidates), flush=True)

    if not candidates:
        print("NO NEW NEWS")
        return

    input_data = {
        "published_headlines": history["titles"][-30:],
        "items": [
            {"i": i, "title": a["title"], "summary": a["description"], "published": a["date"]}
            for i, a in enumerate(candidates)
        ]
    }

    result = gemini(PROMPT + "\n\nNEWS DATA:\n" + json.dumps(input_data, ensure_ascii=False))
    if not isinstance(result, list):
        print("GEMINI FAILED")
        return

    translated = {item.get("i"): item for item in result if isinstance(item, dict)}

    published = False

    for i, article in enumerate(candidates):
        item = translated.get(i)
        if not item:
            continue
        if item.get("skip") or item.get("dup"):
            print("SKIPPED:", article["title"][:60])
            history["keys"].append(article["link"])
            continue

        title = str(item.get("title", "")).strip()
        body = str(item.get("text", "")).strip()
        if not title or not body or len(body) < 50:
            continue

        photo = get_article_photo(article)
        if not photo:
            print("NO PHOTO → skip:", title[:50])
            history["keys"].append(article["link"])
            continue

        print("\n=== PREVIEW ===")
        print(build_caption(title, body))
        print("===============\n")

        if DRY_RUN:
            print("DRY RUN")
            published = True
            break

        if send_post(photo, title, body):
            history["keys"].append(article["link"])
            history["titles"].append(title)
            save_history(history)
            print(">>> SUCCESS: PUBLISHED WITH PHOTO <<<")
            published = True
            break
        else:
            print("Telegram failed")

    if not published:
        print("NO POST PUBLISHED THIS RUN")

    if not DRY_RUN:
        save_history(history)


if __name__ == "__main__":
    main()
