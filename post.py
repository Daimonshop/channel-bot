import os
import re
import json
import html
import time
import logging
import hashlib
import base64
import zlib
import requests
import xml.etree.ElementTree as ET

from io import BytesIO
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import (
    quote, urljoin, urlparse, parse_qsl, urlencode
)

from PIL import Image, ImageOps
from bs4 import BeautifulSoup
from googlenewsdecoder import gnewsdecoder


# ==========================================
# CONFIG
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("persian-news")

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
PROMO_TEXT = "شرط‌بندی در سطح بین‌المللی 👇"

HISTORY_FILE = "news_sent.json"

IRAN_TIME = timezone(
    timedelta(hours=3, minutes=30)
)

MAX_POSTS = 1
MAX_CANDIDATES = 45

MIN_COMEDY_SCORE = 8
MAX_VIDEO_BYTES = 45 * 1024 * 1024

MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash"
]

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


# ==========================================
# EMBEDDED LOGO
# ==========================================

LOGO_WIDTH = 180
LOGO_HEIGHT = 56

LOGO_DATA = (
    "c-r07!EUr55CC9i0~b#;Szf}Y;7`gO6L=rnr0-#RGCt)mGt9`UYkO(Zl!MFee#poSsMHU(jLogRw0?dp*ltRV)LXiRn^HdKP&Cl6iu-dMb2fBqUp}UVZ#|vhRB<lDvJ)csoo$bEL&|(Lll*gn%iItV<7JXLPjF=HFl4pi`H0KhP@GBlluVWz_dfZTj&A2U3Uh*Gt`4Kcr}VVgS2!_tb=ZvAE12?#Z7xe$b6pl2LpH={$Roa0>`EG;rd+VP!1Sbu>y>)gmIv%HWXHJF(D)p4$fIOHicY3ew79hcU*UnU-{Y>q98r#h;~w9pBX)^!uJKGya9^+?>@V?DajAHyQIuub3Srw{f)(L(!2NuJw|&iZbd5RWTA?+_S+;cf+HE+tn9i4eK2&JMsbbUMV>x3067q`W<m%3`laSZ0JW+QnXTn&Xv>a0VEnZrT<tcb~T67zZe7evP_Vx^`iVf{+I`0IJPcUr~9AXZ&zv8jQlnxBW%=<cOajNHjO}U%*6-ro&j^8M`J@}i#K48P$aewa9`{DruZ^Jh(wF@kLXll3_*Qr0&3~eA~jMfG~!G-k>^nI`pz187v{=Ht}J7_(;DjTB-DTH(tg%9ieL$=n&u(o6`aZ;dPLR|HbVz}Ec?hL^M7YFy^Y_j?rYoa~CFHF^ciwmUD"
)


def load_embedded_logo():

    raw = zlib.decompress(
        base64.b85decode(
            LOGO_DATA.encode("ascii")
        )
    )

    expected = LOGO_WIDTH * LOGO_HEIGHT // 4

    if len(raw) != expected:
        raise ValueError("Invalid embedded logo")

    colors = {
        0: (0, 0, 0, 0),
        1: (255, 255, 255, 255),
        2: (20, 155, 240, 255),
        3: (20, 155, 240, 255)
    }

    pixels = []

    for byte in raw:
        for shift in (0, 2, 4, 6):
            value = (byte >> shift) & 3
            pixels.append(colors[value])

    logo = Image.new(
        "RGBA",
        (LOGO_WIDTH, LOGO_HEIGHT)
    )

    logo.putdata(pixels)

    return logo


def add_watermark(photo):

    try:
        photo.seek(0)

        with Image.open(photo) as original:
            background = original.convert("RGBA")

        logo = load_embedded_logo()

        width, height = background.size

        target_width = min(
            max(90, int(width * 0.23)),
            int(width * 0.35)
        )

        target_height = int(
            target_width * logo.height / logo.width
        )

        max_height = int(height * 0.20)

        if target_height > max_height:
            target_height = max_height
            target_width = int(
                target_height * logo.width / logo.height
            )

        logo = logo.resize(
            (target_width, target_height),
            Image.Resampling.LANCZOS
        )

        margin = max(
            10,
            int(width * 0.025)
        )

        background.alpha_composite(
            logo,
            (margin, margin)
        )

        output = BytesIO()

        background.convert("RGB").save(
            output,
            "JPEG",
            quality=88,
            optimize=True
        )

        output.seek(0)

        return output

    except Exception as e:
        log.error("WATERMARK ERROR: %s", str(e)[:150])
        return None


# ==========================================
# TRUSTED SOURCES
# ==========================================

# These domains are preferred for sports news.
# Google News search results are still checked
# by Gemini before publication.

TRUSTED_SPORTS_DOMAINS = [
    "espn.com",
    "espn.co.uk",
    "skysports.com",
    "bbc.com",
    "bbc.co.uk",
    "sports.yahoo.com",
    "theguardian.com",
    "reuters.com",
    "apnews.com",
    "theathletic.com",
    "rnz.co.nz",
    "varzesh3.ir",
    "tasnimnews.ir",
    "khabaronline.ir",
    "isna.ir",
    "mehrnews.com",
    "sportstiger.com",
    "awfulannouncing.com"
]


# ==========================================
# SEARCH SOURCES
# ==========================================

# category:
# funny
# sports
# company

SEARCHES = [

    # ======================================
    # IRANIAN SPORTS COMEDY
    # ======================================

    ('site:varzesh3.ir اتفاق بامزه فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir سوتی فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir اتفاق خنده دار when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir جشن گل بامزه when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir حاشیه طنز فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:tasnimnews.ir اتفاق بامزه فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:tasnimnews.ir پنالتی عجیب when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:khabaronline.ir اتفاق خنده دار ورزش when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:khabaronline.ir سوتی فوتبالی when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:isna.ir اتفاق بامزه ورزش when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:mehrnews.com اتفاق خنده دار فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir مصاحبه بامزه بازیکن when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir واکنش خنده دار بازیکن when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir اتفاق بامزه فوتسال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir اتفاق بامزه والیبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    # ======================================
    # INTERNATIONAL SPORTS COMEDY
    # ======================================

    ('site:sports.yahoo.com funny sports when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:sports.yahoo.com sports blooper when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:espn.com funny sports moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:espn.com funny mascot when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:skysports.com funny football when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:bbc.com/sport funny moment when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:theguardian.com/sport funny moment when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:awfulannouncing.com blooper when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:rnz.co.nz/news/sport funny when:5d',
     "en-US", "NZ", "NZ:en", "funny"),

    ('site:sportstiger.com funny sports when:5d',
     "en-US", "IN", "IN:en", "funny"),

    ('site:sports.yahoo.com NBA funny moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:espn.com NFL funny moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:skysports.com F1 funny moment when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:bbc.com/sport tennis funny moment when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:sports.yahoo.com cricket funny moment when:5d',
     "en-US", "IN", "IN:en", "funny"),

    ('site:espn.com funny athlete interview when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:sports.yahoo.com funny fan moment when:5d',
     "en-US", "US", "US:en", "funny"),

    # ======================================
    # MAJOR SPORTS NEWS
    # ======================================

    ('site:espn.com Champions League final result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('site:skysports.com Premier League major result when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('site:bbc.com/sport World Cup result when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('site:espn.com NBA Finals result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('site:espn.com UFC main event result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('site:skysports.com Formula 1 winner when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('site:varzesh3.ir نتیجه دربی when:2d',
     "fa", "IR", "IR:fa", "sports"),

    ('site:tasnimnews.ir نتیجه مهم تیم ملی when:2d',
     "fa", "IR", "IR:fa", "sports"),

    # ======================================
    # COMPANY NEWS
    # ======================================

    ('"1xBet" partnership when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" sponsorship when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" charity when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" award when:14d',
     "en-US", "US", "US:en", "company"),

    ('site:yogonet.com "1xBet" when:14d',
     "en-US", "US", "US:en", "company"),

    ('site:focusgn.com "1xBet" when:14d',
     "en-US", "US", "US:en", "company"),

    ('site:igamingbusiness.com "1xBet" when:14d',
     "en-US", "US", "US:en", "company"),

    ('site:sbcnews.co.uk "1xBet" when:14d',
     "en-US", "GB", "GB:en", "company"),

    ('site:gamblinginsider.com "1xBet" when:14d',
     "en-US", "GB", "GB:en", "company"),

    ('site:sigma.world "1xBet" when:14d',
     "en-US", "GB", "GB:en", "company"),

    ('"1xBet" новости when:14d',
     "ru", "RU", "RU:ru", "company"),

    ('"1xBet" noticias when:14d',
     "es", "ES", "ES:es", "company"),

    ('"1xBet" actualités when:14d',
     "fr", "FR", "FR:fr", "company")
]


# ==========================================
# UTILITIES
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

    stop = {
        "شرکت", "خبر", "اعلام", "کرد",
        "شد", "است", "به", "از",
        "در", "با", "و", "که",
        "the", "and", "for", "with",
        "has", "have", "announces",
        "announced", "news", "new"
    }

    return set(
        word for word in title.split()
        if word not in stop and len(word) > 2
    )


def is_similar(title, old_titles):

    current = normalize_title(title)

    if not current:
        return True

    for old in old_titles:

        previous = normalize_title(old)

        if not previous:
            continue

        intersection = len(current & previous)
        union = len(current | previous)

        if not union:
            continue

        jaccard = intersection / union

        containment = intersection / min(
            len(current),
            len(previous)
        )

        if jaccard >= 0.55 or containment >= 0.80:
            return True

    return False


def canonical_url(url):

    if not valid_url(url):
        return ""

    parsed = urlparse(url)

    tracking = {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_content",
        "utm_term",
        "fbclid",
        "gclid"
    }

    params = [
        (k, v)
        for k, v in parse_qsl(
            parsed.query,
            keep_blank_values=True
        )
        if k.lower() not in tracking
    ]

    query = urlencode(params)
    path = parsed.path.rstrip("/") or "/"

    return (
        parsed.netloc.lower()
        + path
        + ("?" + query if query else "")
    )


def hash_value(value):

    return hashlib.sha256(
        str(value).encode("utf-8")
    ).hexdigest()


# ==========================================
# HISTORY
# ==========================================

def load_history():

    result = {
        "keys": [],
        "titles": [],
        "rejected": [],
        "published_urls": [],
        "event_keys": [],
        "published_categories": []
    }

    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            old = json.load(f)

        if isinstance(old, list):
            result["keys"] = old

        elif isinstance(old, dict):
            for key in result:
                value = old.get(key, [])

                if isinstance(value, list):
                    result[key] = value

    except (OSError, ValueError):
        pass

    return result


def save_history(data):

    limits = {
        "keys": 3000,
        "titles": 1000,
        "rejected": 3000,
        "published_urls": 3000,
        "event_keys": 3000,
        "published_categories": 1000
    }

    result = {}

    for key, limit in limits.items():

        values = data.get(key, [])

        if key != "published_categories":
            values = list(dict.fromkeys(values))

        result[key] = values[-limit:]

    temp = HISTORY_FILE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(
            result,
            f,
            ensure_ascii=False,
            indent=2
        )

    os.replace(temp, HISTORY_FILE)


def preferred_category(history):

    categories = history.get(
        "published_categories", []
    )

    position = len(categories) % 5

    if position < 4:
        return "funny"

    return "nonfunny"


# ==========================================
# MEDIA FROM RSS
# ==========================================

def rss_media(item):

    images = []
    videos = []

    for element in item.iter():

        tag = element.tag.split("}")[-1].lower()

        url = element.attrib.get("url", "")

        mime = element.attrib.get(
            "type", ""
        ).lower()

        medium = element.attrib.get(
            "medium", ""
        ).lower()

        if not valid_url(url):
            continue

        if tag == "thumbnail":
            images.append(url)

        elif tag in ("content", "enclosure"):

            if (
                mime.startswith("video/mp4")
                or medium == "video"
                or urlparse(url).path.lower().endswith(".mp4")
            ):
                videos.append(url)

            elif (
                mime.startswith("image/")
                or medium == "image"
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

    return (
        list(dict.fromkeys(images)),
        list(dict.fromkeys(videos))
    )


# ==========================================
# COLLECT NEWS
# ==========================================

def collect_news():

    articles = {}
    now = datetime.now(timezone.utc)

    for query, hl, gl, ceid, category in SEARCHES:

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
                "RSS %s %s: %s",
                category,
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

                if category == "company":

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

                    pub = pub.astimezone(
                        timezone.utc
                    )

                except (TypeError, ValueError):
                    continue

                if pub > now + timedelta(days=1):
                    continue

                if category == "funny":

                    if pub < now - timedelta(days=5):
                        continue

                elif category == "sports":

                    if pub < now - timedelta(hours=48):
                        continue

                else:

                    if pub < now - timedelta(days=14):
                        continue

                images, videos = rss_media(item)

                if link not in articles:

                    articles[link] = {
                        "title": title,
                        "description": desc[:1500],
                        "link": link,
                        "date": pub,
                        "images": images,
                        "videos": videos,
                        "category": category
                    }

                else:

                    old = articles[link]

                    old["images"] = list(
                        dict.fromkeys(
                            old["images"] + images
                        )
                    )

                    old["videos"] = list(
                        dict.fromkeys(
                            old["videos"] + videos
                        )
                    )

                    if category == "funny":
                        old["category"] = "funny"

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


# ==========================================
# GOOGLE NEWS URL
# ==========================================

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


# ==========================================
# PAGE MEDIA
# ==========================================

def page_media(url):

    images = []
    videos = []

    try:

        response = SESSION.get(
            url,
            timeout=25
        )

        response.raise_for_status()

        if "html" not in response.headers.get(
            "Content-Type", ""
        ).lower():
            return images, videos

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

            value = tag.get(
                "content", ""
            ).strip()

            if not value:
                continue

            media_url = urljoin(
                response.url,
                html.unescape(value)
            )

            if not valid_url(media_url):
                continue

            if name in (
                "og:image",
                "og:image:url",
                "og:image:secure_url",
                "twitter:image"
            ):
                images.append(media_url)

            if name in (
                "og:video",
                "og:video:url",
                "og:video:secure_url",
                "twitter:player:stream"
            ):
                videos.append(media_url)

        for video in soup.find_all("video"):

            src = video.get("src", "")

            if src:
                videos.append(
                    urljoin(response.url, src)
                )

            for source in video.find_all("source"):

                src = source.get("src", "")

                if src:
                    videos.append(
                        urljoin(response.url, src)
                    )

        for script in soup.find_all(
            "script",
            type="application/ld+json"
        ):

            try:
                data = json.loads(
                    script.string or script.get_text()
                )
            except (ValueError, TypeError):
                continue

            def visit(value):

                if isinstance(value, list):

                    for x in value:
                        visit(x)

                elif isinstance(value, dict):

                    types = value.get("@type", "")

                    if not isinstance(types, list):
                        types = [types]

                    if any(
                        "Article" in str(t)
                        for t in types
                    ):

                        img = value.get("image", [])

                        if not isinstance(img, list):
                            img = [img]

                        for x in img:

                            if isinstance(x, dict):
                                x = x.get("url", "")

                            if isinstance(x, str):
                                images.append(
                                    urljoin(response.url, x)
                                )

                    if "VideoObject" in types:

                        video_url = value.get(
                            "contentUrl", ""
                        )

                        if video_url:
                            videos.append(
                                urljoin(
                                    response.url,
                                    video_url
                                )
                            )

                    if "@graph" in value:
                        visit(value["@graph"])

            visit(data)

    except Exception as e:

        log.warning(
            "PAGE MEDIA ERROR: %s",
            str(e)[:150]
        )

    return (
        list(dict.fromkeys(images)),
        list(dict.fromkeys(videos))
    )


# ==========================================
# IMAGE DOWNLOAD
# ==========================================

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


# ==========================================
# VIDEO DOWNLOAD
# ==========================================

def download_video(url, referer=None):

    if not valid_url(url):
        return None

    # Only direct MP4 files are supported.
    # Do not download embedded players or HLS streams.

    path = urlparse(url).path.lower()

    if not path.endswith(".mp4"):
        return None

    try:

        headers = {}

        if referer:
            headers["Referer"] = referer

        with SESSION.get(
            url,
            headers=headers,
            timeout=35,
            stream=True
        ) as response:

            response.raise_for_status()

            content_type = response.headers.get(
                "Content-Type", ""
            ).lower()

            if (
                "video/mp4" not in content_type
                and "application/octet-stream" not in content_type
            ):
                return None

            size = response.headers.get(
                "Content-Length"
            )

            if size and int(size) > MAX_VIDEO_BYTES:
                return None

            output = BytesIO()

            for chunk in response.iter_content(
                chunk_size=131072
            ):

                output.write(chunk)

                if output.tell() > MAX_VIDEO_BYTES:
                    return None

        output.seek(0)

        # Basic MP4 container validation.
        header = output.read(32)

        if b"ftyp" not in header:
            return None

        output.seek(0)

        log.info(
            "VIDEO DOWNLOADED: %s bytes",
            output.getbuffer().nbytes
        )

        return output

    except Exception as e:

        log.warning(
            "VIDEO ERROR: %s",
            str(e)[:150]
        )

        return None


# ==========================================
# ARTICLE MEDIA
# ==========================================

def get_article_media(article):

    real_url = resolve_news_url(
        article["link"]
    )

    images = list(article.get("images", []))
    videos = list(article.get("videos", []))

    if real_url:

        page_imgs, page_vids = page_media(
            real_url
        )

        images.extend(page_imgs)
        videos.extend(page_vids)

    images = list(dict.fromkeys(images))
    videos = list(dict.fromkeys(videos))

    photo = None

    for url in images:

        photo = download_image(
            url,
            referer=real_url
        )

        if photo:
            break

    if photo is None:

        log.warning(
            "NO VALID ARTICLE PHOTO"
        )

        return None, None, real_url

    branded = add_watermark(photo)

    if branded is None:
        return None, None, real_url

    # Prefer video only when a direct valid MP4 exists.
    for url in videos:

        video = download_video(
            url,
            referer=real_url
        )

        if video:

            log.info(
                "REAL ARTICLE VIDEO ACCEPTED"
            )

            return (
                "video",
                (video, branded),
                real_url or article["link"]
            )

    return (
        "photo",
        branded,
        real_url or article["link"]
    )


# ==========================================
# GEMINI PROMPT
# ==========================================

PROMPT = """
You are a strict professional Persian sports editor.

The channel publishes:
- 80 percent genuinely funny sports news
- 20 percent major sports or company news

FUNNY CATEGORY:

Accept only real, verified and naturally
funny sporting incidents.

A funny headline alone is not enough.

The actual event must be genuinely amusing.

Give every funny item a comedy_score from 0 to 10.

Accept only comedy_score >= 8.

The score must reflect the real event,
not your ability to write jokes.

Reject ordinary news, mildly amusing stories,
forced humor, rumors and invented satire.

Do not mock injuries, tragedies or people.

Use natural, clever Persian humor.

Do not use laughing emojis in headlines.

SPORTS CATEGORY:

Accept only major results and important events:
championship finals, major derbies,
international tournaments and major achievements.

COMPANY CATEGORY:

Accept verified factual 1xBet company news:
partnerships, sponsorships, charity,
awards and important announcements.

GENERAL RULES:

Use only facts supported by the supplied input.

Never invent dates, scores, quotes or statistics.

Reject betting predictions, odds,
freebets and affiliate advertising guides.

Avoid duplicate reports about the same event.

Write a short Persian headline.

Write 2-4 Persian sentences.

For funny news, use witty but factual Persian.

For sports and company news, use a professional tone.

Never insert 1xBet into unrelated sports news.

Return ONLY a JSON array.

Each object must contain:
i, skip, dup, title, text,
reason, event_key, comedy_score, verified

Use JSON booleans for skip, dup and verified.

For funny stories:
verified=true only when the supplied information
clearly supports the actual incident.

Create a stable event_key using the real event,
participants and date, not publisher names.

If information is insufficient, skip the item.
"""


# ==========================================
# GEMINI
# ==========================================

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
                    "GEMINI ERROR: %s",
                    str(e)[:150]
                )

        if attempt < 2:
            time.sleep(5)

    return None


# ==========================================
# CAPTION
# ==========================================

def build_caption(title, body, source, category):

    # No laughing emoji for funny news.
    if category == "funny":

        header = title.strip()
        hashtag = "#طنز_ورزشی"
        source_line = ""

    elif category == "sports":

        header = "🏆 " + title.strip()
        hashtag = "#اخبار_ورزشی"
        source_line = ""

    else:

        header = "📰 " + title.strip()
        hashtag = "#1xBet #اخبار"
        source_line = "\n\n📰 منبع: " + source

    footer = (
        source_line
        + "\n\n🌍 "
        + PROMO_TEXT
        + "\n"
        + hashtag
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


# ==========================================
# TELEGRAM
# ==========================================

def send_post(media_type, media, title, body, source, category):

    caption = build_caption(
        title,
        body,
        source,
        category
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

    data = {
        "chat_id": CHANNEL,
        "caption": caption,
        "reply_markup": json.dumps(
            keyboard,
            ensure_ascii=False
        )
    }

    try:

        if media_type == "video":

            video, cover = media

            video.seek(0)
            cover.seek(0)

            # Video is sent unchanged.
            # Branded cover is supplied separately.
            response = SESSION.post(
                f"https://api.telegram.org/bot{TOKEN}/sendVideo",
                data={
                    **data,
                    "supports_streaming": "true",
                    "cover": "attach://cover_image"
                },
                files={
                    "video": (
                        "news.mp4",
                        video,
                        "video/mp4"
                    ),
                    "cover_image": (
                        "cover.jpg",
                        cover,
                        "image/jpeg"
                    )
                },
                timeout=120
            )

            result = response.json()

            if response.ok and result.get("ok"):

                log.info("TELEGRAM VIDEO SUCCESS")
                return True

            log.warning(
                "VIDEO SEND FAILED: %s",
                str(result)[:250]
            )

            # Fall back to the branded article photo.
            media = cover

        media.seek(0)

        response = SESSION.post(
            f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
            data=data,
            files={
                "photo": (
                    "news.jpg",
                    media,
                    "image/jpeg"
                )
            },
            timeout=100
        )

        result = response.json()

        if response.ok and result.get("ok"):

            log.info("TELEGRAM PHOTO SUCCESS")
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


# ==========================================
# MAIN
# ==========================================

def main():

    log.info(
        "START: VERIFIED PERSIAN SPORTS NEWS BOT"
    )

    if not GEMINI_KEY:
        raise RuntimeError("Missing GEMINI_KEY")

    if not DRY_RUN and (not TOKEN or not CHANNEL):
        raise RuntimeError("Missing Telegram credentials")

    load_embedded_logo()

    history = load_history()

    articles = collect_news()

    published_keys = set(history["keys"])
    rejected_keys = set(history["rejected"])
    published_urls = set(history["published_urls"])

    candidates = []

    for article in articles:

        link = article["link"]

        if link in published_keys:
            continue

        if link in rejected_keys:
            continue

        if canonical_url(link) in published_urls:
            continue

        if is_similar(
            article["title"],
            history["titles"]
        ):
            continue

        candidates.append(article)

    funny_candidates = [
        a for a in candidates
        if a["category"] == "funny"
    ]

    sports_candidates = [
        a for a in candidates
        if a["category"] == "sports"
    ]

    company_candidates = [
        a for a in candidates
        if a["category"] == "company"
    ]

    preferred = preferred_category(history)

    log.info(
        "PREFERRED CATEGORY: %s",
        preferred
    )

    if preferred == "funny":

        candidates = funny_candidates[:MAX_CANDIDATES]

    else:

        candidates = (
            company_candidates[:20]
            + sports_candidates[:25]
        )[:MAX_CANDIDATES]

    log.info(
        "NEW CANDIDATES: %s",
        len(candidates)
    )

    if not candidates:
        log.info("NO SUITABLE NEWS")
        return

    items = []

    for i, article in enumerate(candidates):

        items.append({
            "i": i,
            "category": article["category"],
            "title": article["title"],
            "summary": article["description"],
            "published_at": article["date"].isoformat()
        })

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
    no_media = 0

    used_event_keys = set(history["event_keys"])

    for i, article in enumerate(candidates):

        item = translated.get(i)

        if not item:
            continue

        log.info(
            "GEMINI DECISION %s: skip=%s reason=%s",
            i,
            item.get("skip"),
            str(item.get("reason", ""))[:150]
        )

        if item.get("skip") or item.get("dup"):

            rejected += 1

            if not DRY_RUN:
                history["rejected"].append(
                    article["link"]
                )

            continue

        if article["category"] == "funny":

            try:
                comedy_score = int(
                    item.get("comedy_score", 0)
                )
            except (TypeError, ValueError):
                comedy_score = 0

            verified = item.get("verified") is True

            log.info(
                "COMEDY SCORE=%s VERIFIED=%s",
                comedy_score,
                verified
            )

            if comedy_score < MIN_COMEDY_SCORE:
                rejected += 1
                continue

            if not verified:
                rejected += 1
                continue

        title = str(
            item.get("title") or ""
        ).strip()

        body = str(
            item.get("text") or ""
        ).strip()

        event_key = str(
            item.get("event_key") or ""
        ).strip().lower()

        # Remove laughing emojis from generated headlines.
        if article["category"] == "funny":

            title = re.sub(
                r"[😂🤣😅😆😁😄😃😀]",
                "",
                title
            ).strip()

        if len(title) < 10 or len(body) < 50:
            rejected += 1
            continue

        if is_similar(title, history["titles"]):
            rejected += 1
            continue

        if not event_key:
            rejected += 1
            continue

        event_hash = hash_value(event_key)

        if event_hash in used_event_keys:
            rejected += 1
            continue

        media_type, media, real_url = get_article_media(
            article
        )

        if media is None:

            no_media += 1
            continue

        source = real_url or article["link"]

        canonical_source = canonical_url(source)

        if canonical_source in published_urls:
            rejected += 1
            continue

        try:

            preview = build_caption(
                title,
                body,
                source,
                article["category"]
            )

        except ValueError:
            continue

        log.info(
            "PREVIEW:\n%s",
            preview
        )

        log.info(
            "MEDIA TYPE: %s",
            media_type
        )

        if DRY_RUN:

            log.info("DRY RUN: NO POST SENT")
            break

        success = send_post(
            media_type,
            media,
            title,
            body,
            source,
            article["category"]
        )

        if success:

            history["keys"].append(
                article["link"]
            )

            history["titles"].append(title)

            history["published_urls"].append(
                canonical_source
            )

            history["event_keys"].append(
                event_hash
            )

            history["published_categories"].append(
                article["category"]
            )

            used_event_keys.add(event_hash)
            published_urls.add(canonical_source)

            save_history(history)

            posted += 1

            log.info(
                "SUCCESSFULLY PUBLISHED: %s",
                article["category"]
            )

            if posted >= MAX_POSTS:
                break

    if not DRY_RUN:
        save_history(history)

    log.info(
        "FINAL RESULT: posted=%s rejected=%s no_media=%s",
        posted,
        rejected,
        no_media
    )

    log.info("BOT FINISHED")


if __name__ == "__main__":
    main()
