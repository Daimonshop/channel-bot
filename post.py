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


# ==========================================
# SETTINGS
# ==========================================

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

IRAN_TIME = timezone(
    timedelta(hours=3, minutes=30)
)

MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite"
]

MAX_POSTS = 1

API = f"https://api.telegram.org/bot{TOKEN}/"

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept-Language": "en-US,en;q=0.9"
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


# ==========================================
# SEARCH QUERIES
# ==========================================

SEARCHES = [

    (
        '"1xBet" (sponsorship OR partnership OR sponsor OR announces OR deal OR launch OR charity OR award) when:14d',
        "en-US", "US", "US:en"
    ),

    (
        '"1xBet" when:7d',
        "en-US", "US", "US:en"
    ),

    (
        'site:yogonet.com "1xBet" when:14d',
        "en-US", "US", "US:en"
    ),

    (
        'site:igamingbusiness.com "1xBet" when:14d',
        "en-US", "US", "US:en"
    ),

    (
        'site:focusgn.com "1xBet" when:14d',
        "en-US", "US", "US:en"
    ),

    (
        'site:sbcnews.co.uk "1xBet" when:14d',
        "en-US", "GB", "GB:en"
    ),

    (
        '"1xBet" новости when:10d',
        "ru", "RU", "RU:ru"
    ),

    (
        '"1xBet" noticias when:14d',
        "es", "ES", "ES:es"
    ),

    (
        '"1xBet" notícias when:14d',
        "pt-BR", "BR", "BR:pt"
    ),

    (
        '"1xBet" actualités when:14d',
        "fr", "FR", "FR:fr"
    )
]


# ==========================================
# GENERAL FUNCTIONS
# ==========================================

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

    value = html.unescape(value or "")

    soup = BeautifulSoup(
        value,
        "html.parser"
    )

    text = soup.get_text(" ")

    return re.sub(
        r"\s+",
        " ",
        text
    ).strip()


def normalize_title(value):

    words = re.findall(
        r"\w+",
        (value or "").lower()
    )

    stop = {
        "1xbet",
        "1x",
        "bet",
        "شرکت",
        "خبر",
        "اعلام",
        "کرد",
        "شد",
        "است",
        "به",
        "از",
        "در",
        "با",
        "و",
        "که"
    }

    return set(
        w for w in words
        if w not in stop and len(w) > 2
    )


def is_similar(title, old_titles):

    a = normalize_title(title)

    if not a:
        return True

    for old in old_titles:

        b = normalize_title(old)

        if not b:
            continue

        score = len(a & b) / len(a | b)

        if score > 0.65:
            return True

    return False


# ==========================================
# HISTORY
# ==========================================

def load_history():

    data = {
        "keys": [],
        "titles": []
    }

    try:

        with open(
            HISTORY_FILE,
            "r",
            encoding="utf-8"
        ) as f:

            old = json.load(f)

        if isinstance(old, list):

            data["keys"] = old

        elif isinstance(old, dict):

            data["keys"] = old.get("keys", [])
            data["titles"] = old.get("titles", [])

    except (OSError, ValueError):
        pass

    return data


def save_history(data):

    result = {
        "keys": data["keys"][-3000:],
        "titles": data["titles"][-400:]
    }

    temp_file = HISTORY_FILE + ".tmp"

    with open(
        temp_file,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            result,
            f,
            ensure_ascii=False,
            indent=2
        )

    os.replace(
        temp_file,
        HISTORY_FILE
    )


# ==========================================
# RSS
# ==========================================

def rss_url(query, hl, gl, ceid):

    return (
        "https://news.google.com/rss/search"
        f"?q={quote(query)}"
        f"&hl={hl}"
        f"&gl={gl}"
        f"&ceid={ceid}"
    )


def xml_value(item, name):

    for child in item:

        if child.tag.split("}")[-1] == name:

            return child.text or ""

    return ""


def rss_images(item):

    images = []

    for element in item.iter():

        name = element.tag.split("}")[-1].lower()

        if name in (
            "thumbnail",
            "content",
            "enclosure"
        ):

            url = element.attrib.get("url", "")

            mime = element.attrib.get("type", "")

            if valid_url(url):

                if not mime or mime.startswith("image/"):

                    images.append(url)

    description = xml_value(
        item,
        "description"
    )

    soup = BeautifulSoup(
        html.unescape(description),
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

        try:

            url = rss_url(
                query,
                hl,
                gl,
                ceid
            )

            response = SESSION.get(
                url,
                timeout=30
            )

            response.raise_for_status()

            root = ET.fromstring(
                response.content
            )

            entries = root.findall(".//item")

            log.info(
                "RSS %s: %s articles",
                hl,
                len(entries)
            )

            for item in entries:

                title = clean_text(
                    xml_value(item, "title")
                )

                description = clean_text(
                    xml_value(item, "description")
                )

                link = xml_value(
                    item,
                    "link"
                ).strip()

                if not title or not valid_url(link):
                    continue

                if not re.search(
                    r"1\s*x\s*bet|1xbet",
                    title + " " + description,
                    re.I
                ):
                    continue

                try:

                    pub = parsedate_to_datetime(
                        xml_value(item, "pubDate")
                    )

                    if pub.tzinfo is None:

                        pub = pub.replace(
                            tzinfo=timezone.utc
                        )

                    pub = pub.astimezone(
                        timezone.utc
                    )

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
                        "description": description[:1200],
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

        except (
            requests.RequestException,
            ET.ParseError
        ) as e:

            log.warning(
                "RSS FAILED: %s",
                str(e)[:150]
            )

    result = sorted(
        articles.values(),
        key=lambda x: x["date"],
        reverse=True
    )

    log.info(
        "TOTAL UNIQUE NEWS: %s",
        len(result)
    )

    return result


# ==========================================
# GOOGLE NEWS LINK DECODER
# ==========================================

def resolve_google_news_url(url):

    if urlparse(url).hostname != "news.google.com":
        return url

    try:

        result = gnewsdecoder(
            url,
            timeout=15
        )

        if result.get("success"):

            real_url = result.get(
                "decoded_url",
                ""
            )

            if valid_url(real_url):

                if urlparse(real_url).hostname != "news.google.com":

                    log.info(
                        "GOOGLE NEWS RESOLVED: %s",
                        real_url[:120]
                    )

                    return real_url

    except Exception as e:

        log.warning(
            "GOOGLE NEWS DECODE FAILED: %s",
            str(e)[:150]
        )

    return None


# ==========================================
# IMAGE VALIDATION
# ==========================================

def is_bad_image(url):

    if not valid_url(url):
        return True

    path = urlparse(url).path.lower()

    bad_words = [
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

    if any(word in path for word in bad_words):
        return True

    if path.endswith(
        (".svg", ".gif", ".ico")
    ):
        return True

    return False


# ==========================================
# EXTRACT ORIGINAL ARTICLE IMAGE
# ==========================================

def page_images(url):

    images = []

    try:

        response = SESSION.get(
            url,
            timeout=30,
            allow_redirects=True
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type",
            ""
        ).lower()

        if "html" not in content_type:
            return []

        soup = BeautifulSoup(
            response.content[:1500000],
            "html.parser"
        )

        # FIRST: OG IMAGE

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
                    "content",
                    ""
                ).strip()

                if not value:
                    continue

                image_url = urljoin(
                    response.url,
                    html.unescape(value)
                )

                if not is_bad_image(image_url):

                    images.append(image_url)

        # SECOND: ARTICLE JSON-LD IMAGE

        for script in soup.find_all(
            "script",
            type="application/ld+json"
        ):

            try:

                obj = json.loads(
                    script.string
                    or script.get_text()
                )

            except (ValueError, TypeError):
                continue

            def visit(value):

                if isinstance(value, list):

                    for entry in value:
                        visit(entry)

                elif isinstance(value, dict):

                    article_type = value.get(
                        "@type",
                        ""
                    )

                    types = (
                        article_type
                        if isinstance(article_type, list)
                        else [article_type]
                    )

                    is_article = any(
                        "Article" in str(t)
                        for t in types
                    )

                    if is_article:

                        image_data = value.get(
                            "image",
                            []
                        )

                        if not isinstance(image_data, list):
                            image_data = [image_data]

                        for entry in image_data:

                            if isinstance(entry, dict):

                                image_url = entry.get(
                                    "url",
                                    ""
                                )

                            else:

                                image_url = entry

                            if not isinstance(image_url, str):
                                continue

                            image_url = urljoin(
                                response.url,
                                image_url
                            )

                            if not is_bad_image(image_url):

                                images.append(image_url)

                    if "@graph" in value:

                        visit(value["@graph"])

            visit(obj)

    except requests.RequestException as e:

        log.warning(
            "PAGE IMAGE ERROR: %s",
            str(e)[:150]
        )

    return list(dict.fromkeys(images))


# ==========================================
# DOWNLOAD AND VALIDATE PHOTO
# ==========================================

def make_jpeg_from_url(url, referer=None):

    if is_bad_image(url):
        return None

    try:

        headers = {}

        if referer:
            headers["Referer"] = referer

        with SESSION.get(
            url,
            headers=headers,
            timeout=30,
            stream=True
        ) as response:

            response.raise_for_status()

            content_length = response.headers.get(
                "Content-Length"
            )

            if content_length:

                if int(content_length) > 12000000:
                    return None

            buffer = BytesIO()

            for chunk in response.iter_content(
                chunk_size=65536
            ):

                buffer.write(chunk)

                if buffer.tell() > 12000000:
                    return None

        buffer.seek(0)

        with Image.open(buffer) as source:

            width, height = source.size

            if width < 500 or height < 280:

                log.info(
                    "IMAGE TOO SMALL: %s",
                    url[:100]
                )

                return None

            ratio = width / height

            if ratio < 0.7 or ratio > 3.0:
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

            if output.tell() > 9500000:
                return None

            output.seek(0)

            return output

    except (
        requests.RequestException,
        OSError,
        ValueError
    ) as e:

        log.warning(
            "IMAGE DOWNLOAD FAILED: %s",
            str(e)[:150]
        )

        return None


# ==========================================
# FIND REAL ARTICLE PHOTO
# ==========================================

def get_article_photo(article):

    log.info(
        "FINDING PHOTO: %s",
        article["title"]
    )

    real_link = resolve_google_news_url(
        article["link"]
    )

    candidates = []

    # PRIORITY 1: RSS IMAGE

    for image_url in article.get("images", []):

        candidates.append(
            ("RSS", image_url)
        )

    # PRIORITY 2: PUBLISHER PAGE IMAGE

    if real_link:

        for image_url in page_images(real_link):

            candidates.append(
                ("PUBLISHER", image_url)
            )

    seen = set()

    for source, image_url in candidates:

        if image_url in seen:
            continue

        seen.add(image_url)

        if is_bad_image(image_url):
            continue

        log.info(
            "TRYING %s IMAGE: %s",
            source,
            image_url[:120]
        )

        photo = make_jpeg_from_url(
            image_url,
            referer=real_link
        )

        if photo:

            log.info(
                "REAL PHOTO ACCEPTED FROM %s",
                source
            )

            return (
                photo,
                real_link or article["link"]
            )

    log.warning(
        "NO USABLE REAL PHOTO FOUND"
    )

    return None, real_link


# ==========================================
# GEMINI
# ==========================================

PROMPT = """
You are a cautious professional news editor.

Review the supplied news items about 1xBet.

ACCEPT ONLY:
- Real company announcements
- Sponsorships
- Partnerships
- Charity activities
- Awards
- Company launches

REJECT:
- Betting tips
- Predictions
- Odds
- Freebets
- Promotional offers
- Affiliate advertisements
- How-to articles
- Unverifiable claims

Translate accepted items into natural Persian.

Write 2-4 short informative sentences.

The brand must always be exactly "1xBet".

Never invent facts, names, numbers, dates or quotes.

If the supplied information is insufficient, skip it.

Return ONLY a JSON array.

Each object must contain:
i, skip, dup, title, text

Do not write advertising copy.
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
                                    {
                                        "text": prompt
                                    }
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
                        "GEMINI RESPONSE: %s",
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

            except (
                requests.RequestException,
                KeyError,
                IndexError,
                ValueError
            ) as e:

                log.warning(
                    "GEMINI ERROR: %s",
                    str(e)[:150]
                )

        if attempt < 2:
            time.sleep(5)

    return None


# ==========================================
# TELEGRAM CAPTION
# ==========================================

def build_caption(title, body, source):

    header = "📰 " + title.strip()

    footer = (
        "\n\n📰 منبع: "
        + source
        + "\n\n🔞 فقط برای افراد ۱۸ سال به بالا و در مناطق مجاز."
        + "\n#1xBet #اخبار"
    )

    max_body = (
        1024
        - len(header)
        - len(footer)
        - 2
    )

    if max_body < 80:
        raise ValueError("Caption too long")

    body = body.strip()

    if len(body) > max_body:

        body = (
            body[:max_body - 1]
            .rsplit(" ", 1)[0]
            + "…"
        )

    return (
        header
        + "\n\n"
        + body
        + footer
    )


# ==========================================
# SEND TELEGRAM POST
# ==========================================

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
            API + "sendPhoto",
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

        log.info(
            "TELEGRAM STATUS: %s",
            response.status_code
        )

        if not response.ok or not result.get("ok"):

            log.error(
                "TELEGRAM ERROR: %s",
                str(result)[:400]
            )

            return False

        return True

    except (
        requests.RequestException,
        ValueError
    ) as e:

        log.error(
            "TELEGRAM FAILED: %s",
            str(e)[:150]
        )

        return False


# ==========================================
# MAIN
# ==========================================

def main():

    log.info(
        "START: 1XBET PERSIAN NEWS BOT"
    )

    if not GEMINI_KEY:

        raise RuntimeError(
            "Missing GEMINI_KEY"
        )

    if not DRY_RUN:

        if not TOKEN or not CHANNEL:

            raise RuntimeError(
                "Missing TELEGRAM_TOKEN or CHANNEL_ID"
            )

    log.info(
        "TEHRAN TIME: %s",
        datetime.now(IRAN_TIME).strftime(
            "%Y-%m-%d %H:%M"
        )
    )

    history = load_history()

    articles = collect_news()

    candidates = []

    for article in articles:

        if article["link"] in history["keys"]:
            continue

        if is_similar(
            article["title"],
            history["titles"]
        ):
            continue

        candidates.append(article)

    candidates = candidates[:25]

    log.info(
        "NEW CANDIDATES: %s",
        len(candidates)
    )

    if not candidates:

        log.info("NO NEW NEWS")
        return

    items = []

    for i, article in enumerate(candidates):

        items.append({
            "i": i,
            "title": article["title"],
            "summary": article["description"]
        })

    result = gemini(items)

    if result is None:

        log.error("GEMINI FAILED")
        return

    translated = {
        item.get("i"): item
        for item in result
        if isinstance(item, dict)
        and type(item.get("i")) is int
    }

    posted = 0

    for i, article in enumerate(candidates):

        item = translated.get(i)

        if not item:
            continue

        if item.get("skip") or item.get("dup"):

            if not DRY_RUN:

                history["keys"].append(
                    article["link"]
                )

            continue

        title = str(
            item.get("title") or ""
        ).strip()

        body = str(
            item.get("text") or ""
        ).strip()

        if len(title) < 10:
            continue

        if len(body) < 50:
            continue

        if is_similar(
            title,
            history["titles"]
        ):

            if not DRY_RUN:

                history["keys"].append(
                    article["link"]
                )

            continue

        photo, real_link = get_article_photo(
            article
        )

        if photo is None:

            log.info(
                "NO REAL PHOTO - SKIPPING"
            )

            # Do not permanently mark failed images.
            continue

        source = real_link or article["link"]

        try:

            caption = build_caption(
                title,
                body,
                source
            )

        except ValueError:
            continue

        log.info(
            "PREVIEW:\n%s",
            caption
        )

        if DRY_RUN:

            log.info(
                "DRY RUN: NO POST SENT"
            )

            break

        success = send_post(
            photo,
            title,
            body,
            source
        )

        if success:

            history["keys"].append(
                article["link"]
            )

            history["titles"].append(
                title
            )

            save_history(history)

            posted += 1

            log.info(
                "SUCCESSFULLY PUBLISHED"
            )

            if posted >= MAX_POSTS:
                break

    if not DRY_RUN:

        save_history(history)

    log.info(
        "BOT FINISHED"
    )


if __name__ == "__main__":
    main()
