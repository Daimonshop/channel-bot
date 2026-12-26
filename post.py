import os
import re
import json
import html
import time
import logging
import requests
import xml.etree.ElementTree as ET

from io import BytesIO
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlparse

from PIL import Image, ImageOps
from bs4 import BeautifulSoup
from googlenewsdecoder import gnewsdecoder


# =====================================
# CONFIG
# =====================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("1xbet-news")

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHANNEL = os.getenv("CHANNEL_ID", "").strip()
GEMINI_KEY = os.getenv("GEMINI_KEY", "").strip()

DRY_RUN = os.getenv(
    "DRY_RUN", "false"
).lower() == "true"

PROMO_URL = os.getenv(
    "PROMO_URL",
    "https://refpa-78460.com/L?tag=d_982795m_1237c_&site=982795&ad=1237"
)

PROMO_BUTTON = "🔗 ورود به وب‌سایت 1xBet"

HISTORY_FILE = "news_sent.json"

MAX_POSTS = 1
MAX_CANDIDATES = 40

MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept-Language": "en-US,en;q=0.9"
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


# =====================================
# EXPANDED NEWS SOURCES
# =====================================

SEARCHES = [

    # GENERAL NEWS

    ('"1xBet" when:14d', "en-US", "US", "US:en"),

    ('"1xBet" sponsorship when:14d',
     "en-US", "US", "US:en"),

    ('"1xBet" partnership when:14d',
     "en-US", "US", "US:en"),

    ('"1xBet" announcement when:14d',
     "en-US", "US", "US:en"),

    ('"1xBet" charity when:14d',
     "en-US", "US", "US:en"),

    ('"1xBet" award when:14d',
     "en-US", "US", "US:en"),

    # INDUSTRY NEWS

    ('site:yogonet.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:focusgn.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:igamingbusiness.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:sbcnews.co.uk "1xBet" when:14d',
     "en-US", "GB", "GB:en"),

    # NEW SOURCES

    ('site:gamblinginsider.com "1xBet" when:14d',
     "en-US", "GB", "GB:en"),

    ('site:casinobeats.com "1xBet" when:14d',
     "en-US", "GB", "GB:en"),

    ('site:europeangaming.eu "1xBet" when:14d',
     "en-US", "GB", "GB:en"),

    ('site:sigma.world "1xBet" when:14d',
     "en-US", "GB", "GB:en"),

    ('site:igamingtoday.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:sbcamericas.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    # ADDITIONAL NEWS SOURCES

    ('site:africa.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:ghanaweb.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:pulse.ug "1xBet" when:14d',
     "en-US", "US", "US:en"),

    ('site:mynewsdesk.com "1xBet" when:14d',
     "en-US", "US", "US:en"),

    # RUSSIAN

    ('"1xBet" новости when:14d',
     "ru", "RU", "RU:ru"),

    ('"1xBet" партнерство when:14d',
     "ru", "RU", "RU:ru"),

    ('"1xBet" спонсорство when:14d',
     "ru", "RU", "RU:ru"),

    # SPANISH

    ('"1xBet" noticias when:14d',
     "es", "ES", "ES:es"),

    ('"1xBet" patrocinio when:14d',
     "es", "ES", "ES:es"),

    # PORTUGUESE

    ('"1xBet" notícias when:14d',
     "pt-BR", "BR", "BR:pt"),

    # FRENCH

    ('"1xBet" actualités when:14d',
     "fr", "FR", "FR:fr"),

    ('"1xBet" partenariat when:14d',
     "fr", "FR", "FR:fr")
]


# =====================================
# UTILITIES
# =====================================

def valid_url(url):
    try:
        p = urlparse(url)
        return (
            p.scheme in ("http", "https")
            and bool(p.netloc)
        )
    except Exception:
        return False


def clean_text(value):
    soup = BeautifulSoup(
        html.unescape(value or ""),
        "html.parser"
    )

    return re.sub(
        r"\s+",
        " ",
        soup.get_text(" ")
    ).strip()


def normalize_title(title):

    title = str(title or "").lower()

    title = re.sub(
        r"1\s*x\s*bet|1xbet",
        " ",
        title,
        flags=re.I
    )

    title = re.sub(
        r"[^\w\s]",
        " ",
        title
    )

    stop_words = {
        "شرکت", "خبر", "اعلام",
        "کرد", "شد", "است",
        "به", "از", "در",
        "با", "و", "که",
        "the", "and", "for",
        "with", "has", "have",
        "announces", "announced",
        "news", "new"
    }

    return set(
        word for word in title.split()
        if word not in stop_words
        and len(word) > 2
    )


def is_similar(title, old_titles):

    current = normalize_title(title)

    if not current:
        return True

    for old_title in old_titles:

        previous = normalize_title(old_title)

        if not previous:
            continue

        intersection = len(current & previous)
        union = len(current | previous)

        if union == 0:
            continue

        jaccard = intersection / union

        containment = intersection / min(
            len(current),
            len(previous)
        )

        if jaccard >= 0.55:
            return True

        if containment >= 0.80:
            return True

    return False


# =====================================
# HISTORY
# =====================================

def load_history():

    result = {
        "keys": [],
        "titles": [],
        "rejected": []
    }

    try:
        with open(
            HISTORY_FILE,
            encoding="utf-8"
        ) as f:
            old = json.load(f)

        if isinstance(old, list):
            result["keys"] = old

        elif isinstance(old, dict):

            result["keys"] = old.get("keys", [])
            result["titles"] = old.get("titles", [])
            result["rejected"] = old.get("rejected", [])

    except (OSError, ValueError):
        pass

    return result


def save_history(data):

    result = {
        "keys": data["keys"][-3000:],
        "titles": data["titles"][-400:],
        "rejected": data["rejected"][-3000:]
    }

    temp = HISTORY_FILE + ".tmp"

    with open(
        temp,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            result,
            f,
            ensure_ascii=False,
            indent=2
        )

    os.replace(temp, HISTORY_FILE)


# =====================================
# RSS
# =====================================

def rss_images(item):

    images = []

    for element in item.iter():

        tag = element.tag.split("}")[-1].lower()

        if tag in (
            "thumbnail",
            "content",
            "enclosure"
        ):

            url = element.attrib.get("url", "")
            mime = element.attrib.get("type", "")

            if valid_url(url) and (
                not mime or mime.startswith("image/")
            ):
                images.append(url)

    for child in item:

        if child.tag.split("}")[-1] == "description":

            soup = BeautifulSoup(
                html.unescape(child.text or ""),
                "html.parser"
            )

            for img in soup.find_all("img"):

                url = img.get("src", "")

                if valid_url(url):
                    images.append(url)

    return list(dict.fromkeys(images))


def collect_news():

    articles = {}
    now = datetime.now(timezone.utc)

    for query, hl, gl, ceid in SEARCHES:

        url = (
            "https://news.google.com/rss/search"
            f"?q={quote(query)}"
            f"&hl={hl}&gl={gl}&ceid={ceid}"
        )

        try:

            response = SESSION.get(
                url,
                timeout=25
            )

            response.raise_for_status()

            root = ET.fromstring(response.content)

            entries = root.findall(".//item")

            log.info(
                "RSS %s: %s articles",
                hl,
                len(entries)
            )

            for item in entries:

                values = {}

                for child in item:

                    name = child.tag.split("}")[-1]
                    values[name] = child.text or ""

                title = clean_text(
                    values.get("title")
                )

                desc = clean_text(
                    values.get("description")
                )

                link = values.get(
                    "link", ""
                ).strip()

                if not title or not valid_url(link):
                    continue

                if not re.search(
                    r"1\s*x\s*bet|1xbet",
                    title + " " + desc,
                    re.I
                ):
                    continue

                try:

                    pub = parsedate_to_datetime(
                        values.get("pubDate", "")
                    )

                    if pub.tzinfo is None:
                        pub = pub.replace(
                            tzinfo=timezone.utc
                        )

                    pub = pub.astimezone(timezone.utc)

                except (TypeError, ValueError):
                    continue

                if pub < now - timedelta(days=14):
                    continue

                if pub > now + timedelta(days=1):
                    continue

                images = rss_images(item)

                if link not in articles:

                    articles[link] = {
                        "title": title,
                        "description": desc[:1500],
                        "link": link,
                        "date": pub,
                        "images": images
                    }

                else:

                    old_images = articles[link]["images"]

                    articles[link]["images"] = list(
                        dict.fromkeys(
                            old_images + images
                        )
                    )

        except Exception as e:

            log.warning(
                "RSS ERROR: %s",
                str(e)[:150]
            )

    result = sorted(
        articles.values(),
        key=lambda a: a["date"],
        reverse=True
    )

    log.info(
        "TOTAL UNIQUE NEWS: %s",
        len(result)
    )

    return result


# =====================================
# GOOGLE NEWS URL
# =====================================

def resolve_news_url(url):

    if urlparse(url).hostname != "news.google.com":
        return url

    try:

        result = gnewsdecoder(
            url,
            timeout=15
        )

        if result.get("success"):

            real = result.get(
                "decoded_url", ""
            )

            if valid_url(real):

                if urlparse(real).hostname != "news.google.com":
                    return real

    except Exception as e:

        log.warning(
            "GOOGLE NEWS ERROR: %s",
            str(e)[:150]
        )

    return None


# =====================================
# IMAGE FILTER
# =====================================

def bad_image(url):

    if not valid_url(url):
        return True

    path = urlparse(url).path.lower()

    bad = [
        "favicon",
        "avatar",
        "sprite",
        "tracking",
        "pixel",
        "1x1",
        "placeholder",
        "logo",
        "icon"
    ]

    return (
        any(word in path for word in bad)
        or path.endswith(
            (".svg", ".gif", ".ico")
        )
    )


# =====================================
# PAGE IMAGE
# =====================================

def page_images(url):

    images = []

    try:

        response = SESSION.get(
            url,
            timeout=25
        )

        response.raise_for_status()

        if "html" not in response.headers.get(
            "Content-Type", ""
        ).lower():
            return []

        soup = BeautifulSoup(
            response.content[:1500000],
            "html.parser"
        )

        for tag in soup.find_all("meta"):

            name = (
                tag.get("property")
                or tag.get("name")
                or ""
            ).lower()

            if name in (
                "og:image",
                "og:image:url",
                "og:image:secure_url",
                "twitter:image",
                "twitter:image:src"
            ):

                value = tag.get(
                    "content", ""
                ).strip()

                if value:

                    image_url = urljoin(
                        response.url,
                        html.unescape(value)
                    )

                    if not bad_image(image_url):
                        images.append(image_url)

        for script in soup.find_all(
            "script",
            type="application/ld+json"
        ):

            try:

                data = json.loads(
                    script.string
                    or script.get_text()
                )

            except (ValueError, TypeError):
                continue

            def visit(value):

                if isinstance(value, list):

                    for x in value:
                        visit(x)

                elif isinstance(value, dict):

                    types = value.get(
                        "@type", ""
                    )

                    if not isinstance(types, list):
                        types = [types]

                    if any(
                        "Article" in str(t)
                        for t in types
                    ):

                        img = value.get(
                            "image", []
                        )

                        if not isinstance(img, list):
                            img = [img]

                        for x in img:

                            if isinstance(x, dict):
                                x = x.get("url", "")

                            if isinstance(x, str):

                                image_url = urljoin(
                                    response.url,
                                    x
                                )

                                if not bad_image(image_url):
                                    images.append(image_url)

                    if "@graph" in value:
                        visit(value["@graph"])

            visit(data)

    except Exception as e:

        log.warning(
            "PAGE IMAGE ERROR: %s",
            str(e)[:150]
        )

    return list(dict.fromkeys(images))


# =====================================
# DOWNLOAD IMAGE
# =====================================

def download_image(url, referer=None):

    if bad_image(url):
        return None

    try:

        headers = {}

        if referer:
            headers["Referer"] = referer

        with SESSION.get(
            url,
            headers=headers,
            timeout=25,
            stream=True
        ) as response:

            response.raise_for_status()

            size = response.headers.get(
                "Content-Length"
            )

            if size and int(size) > 12000000:
                return None

            buffer = BytesIO()

            for chunk in response.iter_content(65536):

                buffer.write(chunk)

                if buffer.tell() > 12000000:
                    return None

        buffer.seek(0)

        with Image.open(buffer) as source:

            w, h = source.size

            if w < 500 or h < 280:
                return None

            if not 0.7 <= w / h <= 3.0:
                return None

            image = ImageOps.exif_transpose(
                source
            ).convert("RGB")

            image.thumbnail(
                (1600, 1600),
                Image.Resampling.LANCZOS
            )

            output = BytesIO()

            image.save(
                output,
                "JPEG",
                quality=88,
                optimize=True
            )

            output.seek(0)

            return output

    except Exception as e:

        log.warning(
            "IMAGE ERROR: %s",
            str(e)[:150]
        )

        return None


# =====================================
# ARTICLE PHOTO
# =====================================

def get_article_photo(article):

    log.info(
        "FINDING PHOTO: %s",
        article["title"]
    )

    real_url = resolve_news_url(
        article["link"]
    )

    candidates = [
        ("RSS", u)
        for u in article.get("images", [])
    ]

    if real_url:

        candidates.extend(
            ("PAGE", u)
            for u in page_images(real_url)
        )

    seen = set()

    for source, url in candidates:

        if url in seen:
            continue

        seen.add(url)

        photo = download_image(
            url,
            referer=real_url
        )

        if photo:

            log.info(
                "PHOTO ACCEPTED FROM %s: %s",
                source,
                url[:120]
            )

            return (
                photo,
                real_url or article["link"]
            )

    log.warning(
        "NO VALID PHOTO: %s",
        article["title"]
    )

    return None, real_url


# =====================================
# GEMINI
# =====================================

PROMPT = """
You are a cautious professional news editor.

Review the supplied news items about 1xBet.

Accept only factual company news:
- Sponsorships
- Partnerships
- Company announcements
- Charity activities
- Awards
- Company launches

Reject:
- Betting tips
- Predictions
- Odds
- Freebets
- Promotional offers
- Affiliate advertisements
- How-to articles
- Unsupported claims

Translate accepted items into natural Persian.

Write 2-4 informative sentences.

Never invent facts, names, dates or quotes.

Keep the brand exactly "1xBet".

Return ONLY a JSON array.

Each object must contain:
i, skip, dup, title, text, reason

Use JSON booleans for skip and dup.

If information is insufficient, skip the item.
"""


def gemini(items):

    prompt = (
        PROMPT
        + "\n\n"
        + json.dumps(
            {"items": items},
            ensure_ascii=False
        )
    )

    for attempt in range(3):

        for model in MODELS:

            try:

                url = (
                    "https://generativelanguage.googleapis.com"
                    f"/v1beta/models/{model}:generateContent"
                )

                response = SESSION.post(
                    url,
                    headers={
                        "x-goog-api-key": GEMINI_KEY
                    },
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {"text": prompt}
                                ]
                            }
                        ],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0.1
                        }
                    },
                    timeout=100
                )

                log.info(
                    "GEMINI %s: %s",
                    model,
                    response.status_code
                )

                if not response.ok:
                    log.warning(
                        "GEMINI ERROR: %s",
                        response.text[:200]
                    )
                    continue

                text = response.json()[
                    "candidates"
                ][0]["content"]["parts"][0]["text"]

                text = re.sub(
                    r"^```(?:json)?\s*|\s*```$",
                    "",
                    text.strip()
                )

                result = json.loads(text)

                if isinstance(result, list):
                    return result

            except Exception as e:

                log.warning(
                    "GEMINI FAILED: %s",
                    str(e)[:150]
                )

        if attempt < 2:
            time.sleep(5)

    return None


# =====================================
# TELEGRAM
# =====================================

def build_caption(title, body, source):

    header = "📰 " + title.strip()

    footer = (
        "\n\n📰 منبع: " + source
        + "\n\n🔞 فقط برای افراد ۱۸ سال به بالا و در مناطق مجاز."
        + "\n#1xBet #اخبار"
    )

    available = (
        1024
        - len(header)
        - len(footer)
        - 2
    )

    if available < 80:
        raise ValueError("Caption too long")

    body = body.strip()

    if len(body) > available:

        body = (
            body[:available - 1]
            .rsplit(" ", 1)[0]
            + "…"
        )

    return header + "\n\n" + body + footer


def send_post(photo, title, body, source):

    caption = build_caption(
        title,
        body,
        source
    )

    keyboard = {
        "inline_keyboard": [
            [
                {
                    "text": PROMO_BUTTON,
                    "url": PROMO_URL
                }
            ]
        ]
    }

    photo.seek(0)

    try:

        response = SESSION.post(
            f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
            data={
                "chat_id": CHANNEL,
                "caption": caption,
                "reply_markup": json.dumps(
                    keyboard,
                    ensure_ascii=False
                )
            },
            files={
                "photo": (
                    "news.jpg",
                    photo,
                    "image/jpeg"
                )
            },
            timeout=100
        )

        result = response.json()

        if response.ok and result.get("ok"):

            log.info(
                "TELEGRAM POST SUCCESS"
            )

            return True

        log.error(
            "TELEGRAM REJECTED: %s",
            str(result)[:400]
        )

    except Exception as e:

        log.error(
            "TELEGRAM ERROR: %s",
            str(e)[:150]
        )

    return False


# =====================================
# MAIN
# =====================================

def main():

    log.info(
        "START: 1XBET PERSIAN NEWS BOT"
    )

    if not GEMINI_KEY:
        raise RuntimeError("Missing GEMINI_KEY")

    if not DRY_RUN and (not TOKEN or not CHANNEL):
        raise RuntimeError("Missing Telegram credentials")

    history = load_history()

    articles = collect_news()

    candidates = []

    published_keys = set(history["keys"])
    rejected_keys = set(history["rejected"])

    for article in articles:

        if article["link"] in published_keys:
            continue

        if article["link"] in rejected_keys:
            continue

        if is_similar(
            article["title"],
            history["titles"]
        ):
            continue

        candidates.append(article)

    candidates = candidates[:MAX_CANDIDATES]

    log.info(
        "NEW CANDIDATES: %s",
        len(candidates)
    )

    if not candidates:

        log.info("NO NEW NEWS")
        return

    items = [
        {
            "i": i,
            "title": article["title"],
            "summary": article["description"]
        }
        for i, article in enumerate(candidates)
    ]

    result = gemini(items)

    if result is None:

        log.error("GEMINI FAILED")
        return

    translated = {
        item["i"]: item
        for item in result
        if isinstance(item, dict)
        and type(item.get("i")) is int
    }

    posted = 0
    rejected = 0
    no_photo = 0

    for i, article in enumerate(candidates):

        item = translated.get(i)

        if not item:
            continue

        log.info(
            "GEMINI DECISION %s: skip=%s dup=%s reason=%s",
            i,
            item.get("skip"),
            item.get("dup"),
            str(item.get("reason", ""))[:150]
        )

        if item.get("skip") or item.get("dup"):

            rejected += 1

            if not DRY_RUN:

                history["rejected"].append(
                    article["link"]
                )

            continue

        title = str(
            item.get("title") or ""
        ).strip()

        body = str(
            item.get("text") or ""
        ).strip()

        if len(title) < 10 or len(body) < 50:

            rejected += 1
            continue

        if is_similar(
            title,
            history["titles"]
        ):

            rejected += 1
            continue

        photo, real_url = get_article_photo(
            article
        )

        if photo is None:

            no_photo += 1
            continue

        source = real_url or article["link"]

        try:

            preview = build_caption(
                title,
                body,
                source
            )

        except ValueError:
            continue

        log.info(
            "PREVIEW:\n%s",
            preview
        )

        if DRY_RUN:

            log.info(
                "DRY RUN: NO POST SENT"
            )

            break

        if send_post(
            photo,
            title,
            body,
            source
        ):

            history["keys"].append(
                article["link"]
            )

            history["titles"].append(
                title
            )

            save_history(history)

            posted += 1

            if posted >= MAX_POSTS:
                break

    if not DRY_RUN:
        save_history(history)

    log.info(
        "FINAL RESULT: posted=%s rejected=%s no_photo=%s",
        posted,
        rejected,
        no_photo
    )

    log.info("BOT FINISHED")


if __name__ == "__main__":
    main()
