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
# 2. NEWS SOURCES (منابع بیشتر)
# ==================================================

SEARCHES = [
    # عمومی
    ('"1xBet" when:14d', "en-US", "US", "US:en"),
    ('"1xBet" (sponsorship OR partnership OR announces OR launch OR deal) when:14d', "en-US", "US", "US:en"),
    
    # سایت‌های تخصصی iGaming
    ('site:yogonet.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:igamingbusiness.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:focusgn.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:sbcnews.co.uk "1xBet" when:14d', "en-US", "GB", "GB:en"),
    ('site:calvinayre.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:gamblinginsider.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:igamingtoday.com "1xBet" when:14d', "en-US", "US", "US:en"),
    ('site:casino.org "1xBet" when:14d', "en-US", "US", "US:en"),
    
    # روسی
    ('"1xBet" новости when:14d', "ru", "RU", "RU:ru"),
    ('"1xBet" (партнерство OR спонсор OR запуск) when:14d', "ru", "RU", "RU:ru"),
    ('site:championat.com "1xBet" when:14d', "ru", "RU", "RU:ru"),
    
    # اسپانیایی / پرتغالی / فرانسوی / عربی
    ('"1xBet" noticias when:14d', "es", "ES", "ES:es"),
    ('"1xBet" notícias when:14d', "pt-BR", "BR", "BR:pt"),
    ('"1xBet" actualités when:14d', "fr", "FR", "FR:fr"),
    ('"1xBet" أخبار when:14d', "ar", "SA", "SA:ar"),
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
# 4. RSS COLLECTION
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

            print("RSS:", hl, "articles:", len(entries), flush=True)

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
                except Exception:
                    published = now

                articles.append({
                    "title": title,
                    "description": description[:1800],
                    "link": link,
                    "date": published.isoformat(),
                    "images": extract_rss_images(item)
                })
        except Exception as e:
            print("RSS FAILED:", hl, str(e)[:120], flush=True)

    unique = {}
    for article in articles:
        if article["link"] not in unique:
            unique[article["link"]] = article

    result = list(unique.values())
    result.sort(key=lambda x: x["date"], reverse=True)
    print("TOTAL UNIQUE NEWS:", len(result), flush=True)
    return result


# ==================================================
# 5. GEMINI
# ==================================================

PROMPT = """
You are a professional international news editor.

Your task is to prepare Persian news articles about 1xBet.

STRICT RULES:

1. Only publish genuine news directly related to 1xBet company (announcements, partnerships, sponsorships, technology, business, regulatory, awards, charity, official products).
2. REJECT completely: betting tips, predictions, odds, match previews, "прогноз", "tip", "prediction", freebet offers, pure review sites.
3. Translate naturally into Persian (Farsi).
4. Never invent facts, dates, names or numbers.
5. Write an attractive but factual headline.
6. Write 3 to 5 informative Persian sentences.
7. Do not mention the news source or include any URL.
8. Always write the brand exactly as "1xBet".
9. If the article is not real company news → set skip=true.

Return ONLY a valid JSON array.
Each object: i, skip, dup, title, text
"""


def gemini(prompt, max_attempts=4):
    for attempt in range(1, max_attempts + 1):
        print(f"GEMINI ATTEMPT {attempt}/{max_attempts}", flush=True)

        for model in MODELS:
            endpoint = (
                "https://generativelanguage.googleapis.com/"
                "v1beta/models/" + model + ":generateContent"
            )
            try:
                response = requests.post(
                    endpoint,
                    headers={"x-goog-api-key": GEMINI_KEY},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0.25
                        }
                    },
                    timeout=120
                )
                print("GEMINI:", model, response.status_code, flush=True)

                if response.status_code != 200:
                    print(response.text[:250])
                    continue

                text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
                text = re.sub(r"^```(?:json)?\s*", "", text.strip())
                text = re.sub(r"\s*```$", "", text)
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return parsed
            except Exception as e:
                print("GEMINI ERROR:", model, str(e)[:180], flush=True)

        if attempt < max_attempts:
            print(f"Waiting 12 seconds before retry {attempt + 1}...", flush=True)
            time.sleep(12)

    print("GEMINI FAILED AFTER ALL ATTEMPTS", flush=True)
    return None


# ==================================================
# 6. IMAGE EXTRACTION (تعادل بین سخت‌گیری و موفقیت)
# ==================================================

def valid_url(url):
    if not url:
        return False
    return urlparse(url).scheme in ("http", "https")


def get_page_images(article_url):
    images = []
    try:
        response = requests.get(
            article_url,
            headers=USER_AGENT,
            timeout=30,
            allow_redirects=True
        )
        response.raise_for_status()
        page = response.text[:1200000]

        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']twitter:image["\']',
            r'<meta[^>]+property=["\']og:image:secure_url["\'][^>]+content=["\']([^"\']+)',
            r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)',
            r'<img[^>]+(?:src|data-src)=["\']([^"\']+\.(?:jpg|jpeg|png|webp)[^"\']*)["\']',
            r'srcset=["\']([^"\'\s]+\.(?:jpg|jpeg|png|webp)[^"\']*)',
        ]

        for pattern in patterns:
            for match in re.findall(pattern, page, re.I):
                url = html.unescape(match.strip().split(" ")[0])
                if url:
                    images.append(urljoin(response.url, url))
    except Exception as e:
        print("ARTICLE IMAGE ERROR:", str(e)[:100])
    return list(dict.fromkeys(images))


def is_bad_image_url(url):
    lower = url.lower()
    bad_keywords = [
        "logo", "icon", "avatar", "favicon", "pixel", "1x1", "blank",
        "sprite", "placeholder", "default", "no-image", "dummy",
        "google", "gstatic", "googleusercontent", "lh3.google",
        "ytimg", "emoji", "badge"
    ]
    return any(k in lower for k in bad_keywords) or lower.endswith((".svg", ".gif", ".ico"))


def make_jpeg(url, article_url):
    try:
        headers = {**USER_AGENT, "Referer": article_url}
        response = requests.get(url, headers=headers, timeout=35)
        response.raise_for_status()

        content = response.content
        if len(content) < 8000:
            return None
        if len(content) > 15 * 1024 * 1024:
            return None

        image = Image.open(BytesIO(content))
        image = image.convert("RGB")

        width, height = image.size
        # کمی نرم‌تر از قبل
        if width < 400 or height < 250:
            print(f"Image too small: {width}x{height}")
            return None

        ratio = width / max(height, 1)
        if ratio < 0.35 or ratio > 4.0:
            return None

        image.thumbnail((2200, 2200), Image.Resampling.LANCZOS)

        output = BytesIO()
        image.save(output, format="JPEG", quality=86, optimize=True)
        output.seek(0)

        if output.getbuffer().nbytes > 9 * 1024 * 1024:
            output = BytesIO()
            image.save(output, format="JPEG", quality=72, optimize=True)
            output.seek(0)

        return output
    except Exception as e:
        print("IMAGE ERROR:", url[:60], "→", str(e)[:60])
        return None


def get_article_photo(article):
    urls = list(article.get("images", []))
    urls += get_page_images(article["link"])
    urls = list(dict.fromkeys(urls))

    print(f"Found {len(urls)} candidate images → {article['title'][:50]}")

    for url in urls:
        if not valid_url(url):
            continue
        if is_bad_image_url(url):
            continue

        photo = make_jpeg(url, article["link"])
        if photo:
            print(">>> REAL PHOTO ACCEPTED:", url[:90])
            return photo

    print(">>> NO REAL PHOTO FOUND")
    return None


# ==================================================
# 7. TELEGRAM
# ==================================================

def build_caption(title, body):
    footer = (
        "\n\n"
        "برای ثبت نام وارد شوید\n\n"
        "🔞 فقط برای افراد ۱۸ سال به بالا و در مناطق مجاز.\n"
        "#1xBet #اخبار"
    )
    header = "📰 " + title.strip()
    body = body.strip()

    max_length = 1020 - len(header) - len(footer) - 4
    if len(body) > max_length:
        body = body[:max_length - 1].rsplit(" ", 1)[0] + "…"

    return header + "\n\n" + body + footer


def send_post(photo, title, body):
    keyboard = {
        "inline_keyboard": [[{"text": PROMO_BUTTON, "url": PROMO_URL}]]
    }
    caption = build_caption(title, body)

    response = requests.post(
        API + "sendPhoto",
        data={
            "chat_id": CHANNEL,
            "caption": caption,
            "reply_markup": json.dumps(keyboard, ensure_ascii=False)
        },
        files={"photo": ("news.jpg", photo, "image/jpeg")},
        timeout=120
    )
    print("TELEGRAM:", response.status_code, response.text[:350], flush=True)
    return response.ok and response.json().get("ok") is True


# ==================================================
# 8. MAIN
# ==================================================

def main():
    if not TOKEN or not CHANNEL or not GEMINI_KEY:
        raise RuntimeError("Missing TELEGRAM_TOKEN, CHANNEL_ID or GEMINI_KEY")

    if not DRY_RUN:
        if not PROMO_URL.startswith("https://") or "REPLACE-WITH" in PROMO_URL:
            raise RuntimeError("Set your approved HTTPS PROMO_URL")

    history = load_history()

    print("TEHRAN TIME:", datetime.now(IRAN_TIME).strftime("%Y-%m-%d %H:%M"), flush=True)
    print("DRY RUN:", DRY_RUN)

    articles = collect_news()

    candidates = []
    old_keys = set(history["keys"])
    old_titles = {normalize_title(x) for x in history["titles"]}

    for article in articles:
        if article["link"] in old_keys:
            continue
        if normalize_title(article["title"]) in old_titles:
            continue
        candidates.append(article)

    candidates = candidates[:30]  # بیشتر
    print("NEW CANDIDATES:", len(candidates), flush=True)

    if not candidates:
        print("NO NEW NEWS")
        return

    input_data = {
        "published_headlines": history["titles"][-40:],
        "items": [
            {
                "i": i,
                "title": item["title"],
                "summary": item["description"],
                "published": item["date"]
            }
            for i, item in enumerate(candidates)
        ]
    }

    result = gemini(PROMPT + "\n\nNEWS DATA:\n" + json.dumps(input_data, ensure_ascii=False))

    if not isinstance(result, list):
        print("GEMINI FAILED → WILL RETRY NEXT RUN")
        return

    translated = {
        item.get("i"): item
        for item in result
        if isinstance(item, dict) and isinstance(item.get("i"), int)
    }

    published = False

    for i, article in enumerate(candidates):
        item = translated.get(i)
        if not item:
            continue

        if item.get("skip") or item.get("dup"):
            print("SKIPPED (Gemini):", article["title"][:75])
            history["keys"].append(article["link"])
            continue

        title = str(item.get("title", "")).strip()
        body = str(item.get("text", "")).strip()

        if not title or not body or len(title) > 150 or len(body) < 55:
            continue

        photo = get_article_photo(article)

        if not photo:
            print("NO REAL PHOTO → REJECT:", title[:65])
            history["keys"].append(article["link"])
            continue

        print("\n===== PREVIEW =====")
        print(build_caption(title, body))
        print("IMAGE SIZE:", photo.getbuffer().nbytes)
        print("===================\n")

        if DRY_RUN:
            print("DRY RUN: NOT PUBLISHED")
            published = True
            break

        if send_post(photo, title, body):
            history["keys"].append(article["link"])
            history["titles"].append(title)
            save_history(history)
            print(">>> SUCCESS: NEWS + REAL PHOTO PUBLISHED <<<", flush=True)
            published = True
            break
        else:
            print("TELEGRAM SEND FAILED")

    if not published:
        print("NO POST WITH REAL PHOTO PUBLISHED IN THIS RUN")

    if not DRY_RUN:
        save_history(history)


if __name__ == "__main__":
    main()
