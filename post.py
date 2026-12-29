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
# SETTINGS
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("persian-sports-comedy")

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
# EMBEDDED 1XBET LOGO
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

        log.info("1XBET WATERMARK ADDED")

        return output

    except Exception as e:
        log.error("WATERMARK ERROR: %s", str(e)[:150])
        return None


# ==========================================
# SEARCH SOURCES
# ==========================================

# category:
# funny   = real sports comedy
# sports  = major sporting news
# company = 1xBet company news

SEARCHES = [

    # ======================================
    # IRANIAN SPORTS COMEDY
    # ======================================

    ('طنز فوتبال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق خنده دار فوتبال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق بامزه ورزش ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('سوتی فوتبالیست ایرانی when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('سوتی خنده دار فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('حاشیه بامزه لیگ برتر when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق طنز لیگ برتر فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('مصاحبه بامزه فوتبالیست when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('واکنش خنده دار بازیکن فوتبال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق عجیب و بامزه دروازه بان when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('جشن گل خنده دار فوتبال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق بامزه پرسپولیس when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق بامزه استقلال when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق خنده دار تراکتور when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق بامزه سپاهان when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('طنز فوتسال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق خنده دار والیبال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق بامزه کشتی ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    ('اتفاق خنده دار بسکتبال ایران when:5d',
     "fa", "IR", "IR:fa", "funny"),

    # ======================================
    # IRANIAN PUBLISHERS
    # ======================================

    ('site:varzesh3.ir طنز فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir اتفاق بامزه when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:varzesh3.ir اتفاق عجیب فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:video.varzesh3.com طنز فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:tasnimnews.ir اتفاق بامزه ورزش when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:tasnimnews.ir اتفاق عجیب فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:khabaronline.ir طنز ورزشی when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:khabaronline.ir اتفاق بامزه فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:isna.ir اتفاق جالب فوتبال when:7d',
     "fa", "IR", "IR:fa", "funny"),

    ('site:mehrnews.com اتفاق بامزه ورزش when:7d',
     "fa", "IR", "IR:fa", "funny"),

    # ======================================
    # INTERNATIONAL SPORTS COMEDY
    # ======================================

    ('funny sports moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('hilarious sports moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('sports bloopers when:5d',
     "en-US", "US", "US:en", "funny"),

    ('funny athlete reaction when:5d',
     "en-US", "US", "US:en", "funny"),

    ('funny sports interview when:5d',
     "en-US", "US", "US:en", "funny"),

    ('sports mascot funny moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('sports commentator blooper when:5d',
     "en-US", "US", "US:en", "funny"),

    ('sports funny fan moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('sports unexpected hilarious moment when:5d',
     "en-US", "US", "US:en", "funny"),

    ('funny football moments when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('football funny celebration when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('Premier League funny moment when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('NBA funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('NBA mascot funny incident when:5d',
     "en-US", "US", "US:en", "funny"),

    ('NFL funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('NHL funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('tennis funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('UFC funny interview when:5d',
     "en-US", "US", "US:en", "funny"),

    ('boxing funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('Formula 1 funny radio when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('F1 driver funny interview when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('cricket funny moments when:5d',
     "en-US", "IN", "IN:en", "funny"),

    ('golf funny moments when:5d',
     "en-US", "US", "US:en", "funny"),

    ('rugby funny moments when:5d',
     "en-US", "GB", "GB:en", "funny"),

    # ======================================
    # INTERNATIONAL PUBLISHERS
    # ======================================

    ('site:sports.yahoo.com funny sports when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:espn.com sports bloopers when:5d',
     "en-US", "US", "US:en", "funny"),

    ('site:skysports.com funny sports when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:bbc.com/sport funny when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:awfulannouncing.com blooper when:7d',
     "en-US", "US", "US:en", "funny"),

    ('site:sportstiger.com funny sporting moments when:7d',
     "en-US", "IN", "IN:en", "funny"),

    ('site:theguardian.com/sport funny when:5d',
     "en-US", "GB", "GB:en", "funny"),

    ('site:rnz.co.nz/news/sport unusual when:7d',
     "en-US", "NZ", "NZ:en", "funny"),

    # ======================================
    # MULTILINGUAL COMEDY
    # ======================================

    ('momentos divertidos fútbol when:5d',
     "es", "ES", "ES:es", "funny"),

    ('noticias curiosas deporte when:5d',
     "es", "ES", "ES:es", "funny"),

    ('momentos engraçados futebol when:5d',
     "pt-BR", "BR", "BR:pt", "funny"),

    ('notícias engraçadas esporte when:5d',
     "pt-BR", "BR", "BR:pt", "funny"),

    ('moments drôles football when:5d',
     "fr", "FR", "FR:fr", "funny"),

    ('insolite sport drôle when:5d',
     "fr", "FR", "FR:fr", "funny"),

    ('смешные моменты спорт when:5d',
     "ru", "RU", "RU:ru", "funny"),

    ('курьезы футбол when:5d',
     "ru", "RU", "RU:ru", "funny"),

    # ======================================
    # MAJOR SPORTS NEWS
    # ======================================

    ('Champions League final results when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('Premier League major match results when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('El Clasico match result when:2d',
     "en-US", "ES", "ES:en", "sports"),

    ('World Cup major match result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('NBA Finals result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('Grand Slam tennis final result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('UFC main event result when:2d',
     "en-US", "US", "US:en", "sports"),

    ('Formula 1 Grand Prix winner when:2d',
     "en-US", "GB", "GB:en", "sports"),

    ('دربی استقلال پرسپولیس نتیجه when:2d',
     "fa", "IR", "IR:fa", "sports"),

    ('نتیجه بازی مهم لیگ برتر ایران when:2d',
     "fa", "IR", "IR:fa", "sports"),

    ('نتیجه مسابقه مهم تیم ملی ایران when:2d',
     "fa", "IR", "IR:fa", "sports"),

    # ======================================
    # 1XBET COMPANY NEWS
    # ======================================

    ('"1xBet" when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" sponsorship when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" partnership when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" announcement when:14d',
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

    ('site:ghanaweb.com "1xBet" when:14d',
     "en-US", "US", "US:en", "company"),

    ('"1xBet" новости when:14d',
     "ru", "RU", "RU:ru", "company"),

    ('"1xBet" noticias when:14d',
     "es", "ES", "ES:es", "company"),

    ('"1xBet" notícias when:14d',
     "pt-BR", "BR", "BR:pt", "company"),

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
        word
        for word in title.split()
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

        with open(
            HISTORY_FILE,
            encoding="utf-8"
        ) as f:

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

            values = list(
                dict.fromkeys(values)
            )

        result[key] = values[-limit:]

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


# ==========================================
# COMEDY QUOTA
# ==========================================

def preferred_category(history):

    categories = history.get(
        "published_categories",
        []
    )

    position = len(categories) % 5

    if position < 4:
        return "funny"

    return "nonfunny"


# ==========================================
# RSS IMAGES
# ==========================================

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

    return list(
        dict.fromkeys(images)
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
            f"&hl={hl}"
            f"&gl={gl}"
            f"&ceid={ceid}"
        )

        try:

            response = SESSION.get(
                url,
                timeout=25
            )

            response.raise_for_status()

            root = ET.fromstring(
                response.content
            )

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

                images = rss_images(item)

                if link not in articles:

                    articles[link] = {
                        "title": title,
                        "description": desc[:1500],
                        "link": link,
                        "date": pub,
                        "images": images,
                        "category": category
                    }

                else:

                    articles[link]["images"] = list(
                        dict.fromkeys(
                            articles[link]["images"] + images
                        )
                    )

                    if category == "funny":
                        articles[link]["category"] = "funny"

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
# IMAGE FILTER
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


# ==========================================
# PAGE IMAGES
# ==========================================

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

    return list(
        dict.fromkeys(images)
    )


# ==========================================
# DOWNLOAD IMAGE
# ==========================================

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
# ARTICLE PHOTO
# ==========================================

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

            branded = add_watermark(photo)

            if branded is None:
                return None, real_url

            return (
                branded,
                real_url or article["link"]
            )

    log.warning(
        "NO VALID PHOTO: %s",
        article["title"]
    )

    return None, real_url


# ==========================================
# STRICT GEMINI PROMPT
# ==========================================

PROMPT = """
You are a strict professional Persian sports comedy editor.

Your most important task is to identify
GENUINELY FUNNY, REAL and VERIFIED sports stories.

The channel aims for:
80 percent sports comedy.
20 percent major sports or company news.

DO NOT turn ordinary sports news into comedy.

FUNNY CATEGORY:

Only accept stories where the actual incident
is inherently funny or genuinely amusing.

Examples:
- A verified harmless sporting blooper
- A funny mascot incident
- A genuinely funny athlete reaction
- An amusing real interview
- A harmless unexpected match incident
- A funny real fan interaction
- A comical but verified celebration

IRANIAN SPORTS COMEDY:

Include Iranian football, futsal, wrestling,
volleyball, basketball and other sports.

Iranian stories must meet exactly the same
strict comedy standards as international stories.

Never assume an incident is funny merely
because it is described as strange, unusual,
controversial or embarrassing.

STRICT COMEDY SCORING:

Give every FUNNY candidate a comedy_score
from 0 to 10.

0-3:
Not funny. Ordinary or irrelevant.

4-5:
Mildly amusing but not suitable.

6-7:
Somewhat funny but not strong enough.

8:
Clearly funny and entertaining.

9:
Very funny and memorable.

10:
Exceptionally funny, naturally comic incident.

ONLY ACCEPT FUNNY ITEMS WITH
comedy_score >= 8.

The score must reflect the real incident,
not your ability to write funny prose.

Do not inflate comedy scores.

If the event is merely strange, score it below 8.

If it requires invented jokes to become funny,
score it below 8.

If the source lacks enough details to verify
the incident, reject it.

HUMOR STYLE:

Write witty, natural and intelligent Persian.

Use subtle, clever humor.

Avoid childish jokes, forced punchlines,
repetitive phrases and exaggerated claims.

Do not humiliate athletes, coaches or fans.

Do not joke about injuries, death, violence,
disability, discrimination or tragedies.

Do not invent dialogue or quotations.

Never present satire as factual news.

IMPORTANT SPORTS CATEGORY:

Accept only genuinely major professional
sporting news such as:
- Championship finals
- Important international results
- Major derby results
- Major tournament winners
- Significant sporting achievements

Reject ordinary fixtures and minor results.

COMPANY CATEGORY:

Accept factual news involving 1xBet:
- Sponsorships
- Partnerships
- Charity
- Awards
- Official announcements
- Important developments

GENERAL RULES:

Use only facts supported by the supplied input.

Never invent dates, scores, names or statistics.

Reject betting predictions, odds,
freebets and affiliate advertisements.

Reject vague or unsupported claims.

Avoid duplicates about the same event.

Write a short Persian headline.

Write 2-4 Persian sentences.

For FUNNY:
Use witty Persian without changing facts.

For SPORTS and COMPANY:
Use a professional factual tone.

Never insert 1xBet into unrelated sports news.

Return ONLY a JSON array.

Each object must contain:
i
skip
dup
title
text
reason
event_key
comedy_score
verified

Use JSON booleans for skip, dup and verified.

For FUNNY:
verified must be true only when the supplied
information clearly supports the incident.

For SPORTS and COMPANY:
comedy_score may be 0.

For event_key:
Create a stable lowercase identifier based
on the actual event, participants and date.

Use the same event_key for multiple reports
about the same underlying event.

Do not include publisher names in event_key.

If information is insufficient:
skip=true.

Do not provide gambling recommendations.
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


# ==========================================
# CAPTION
# ==========================================

def build_caption(title, body, source, category):

    if category == "funny":

        header = "😂 " + title.strip()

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

def send_post(photo, title, body, source, category):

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

            log.info("TELEGRAM POST SUCCESS")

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
        "START: STRICT PERSIAN SPORTS COMEDY BOT"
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

        # Mix Iranian and international comedy.
        iranian = [
            a for a in funny_candidates
            if re.search(
                r"[\u0600-\u06FF]",
                a["title"]
            )
        ]

        international = [
            a for a in funny_candidates
            if a not in iranian
        ]

        candidates = (
            iranian[:22]
            + international[:23]
        )[:MAX_CANDIDATES]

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

        log.info(
            "NO SUITABLE CANDIDATES FOR CURRENT QUOTA"
        )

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
    no_photo = 0

    used_event_keys = set(
        history["event_keys"]
    )

    for i, article in enumerate(candidates):

        item = translated.get(i)

        if not item:
            continue

        reason = str(
            item.get("reason", "")
        )

        log.info(
            "GEMINI DECISION %s: skip=%s dup=%s reason=%s",
            i,
            item.get("skip"),
            item.get("dup"),
            reason[:150]
        )

        if item.get("skip") or item.get("dup"):

            rejected += 1

            if not DRY_RUN:

                history["rejected"].append(
                    article["link"]
                )

            continue

        # ==================================
        # STRICT COMEDY VALIDATION
        # ==================================

        if article["category"] == "funny":

            try:

                comedy_score = int(
                    item.get("comedy_score", 0)
                )

            except (TypeError, ValueError):

                comedy_score = 0

            verified = (
                item.get("verified") is True
            )

            log.info(
                "COMEDY CHECK: score=%s verified=%s",
                comedy_score,
                verified
            )

            if comedy_score < MIN_COMEDY_SCORE:

                log.info(
                    "REJECTED: NOT FUNNY ENOUGH"
                )

                rejected += 1

                if not DRY_RUN:
                    history["rejected"].append(
                        article["link"]
                    )

                continue

            if not verified:

                log.info(
                    "REJECTED: COMEDY NOT VERIFIED"
                )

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

        if len(title) < 10 or len(body) < 50:

            rejected += 1
            continue

        if is_similar(
            title,
            history["titles"]
        ):

            rejected += 1
            continue

        if not event_key:

            log.warning(
                "EVENT WITHOUT EVENT KEY"
            )

            rejected += 1
            continue

        event_hash = hash_value(event_key)

        if event_hash in used_event_keys:

            log.info(
                "SKIPPED DUPLICATE EVENT"
            )

            rejected += 1
            continue

        photo, real_url = get_article_photo(
            article
        )

        if photo is None:

            no_photo += 1
            continue

        source = real_url or article["link"]

        canonical_source = canonical_url(
            source
        )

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

        if DRY_RUN:

            log.info(
                "DRY RUN: NO POST SENT"
            )

            break

        success = send_post(
            photo,
            title,
            body,
            source,
            article["category"]
        )

        if success:

            history["keys"].append(
                article["link"]
            )

            history["titles"].append(
                title
            )

            history["published_urls"].append(
                canonical_source
            )

            history["event_keys"].append(
                event_hash
            )

            history["published_categories"].append(
                article["category"]
            )

            used_event_keys.add(
                event_hash
            )

            published_urls.add(
                canonical_source
            )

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
        "FINAL RESULT: posted=%s rejected=%s no_photo=%s",
        posted,
        rejected,
        no_photo
    )

    log.info("BOT FINISHED")


if __name__ == "__main__":
    main()
