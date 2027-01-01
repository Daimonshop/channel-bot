import os
import json
import random
import hashlib
import logging
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import requests
import yt_dlp


# ==========================================
# SETTINGS
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("SPORTS_VIDEO_BOT")

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHANNEL = os.getenv("CHANNEL_ID", "").strip()

DRY_RUN = os.getenv(
    "DRY_RUN", "false"
).lower() == "true"

PROMO_URL = os.getenv(
    "PROMO_URL",
    "https://refpa-78460.com/L?tag=d_982795m_1237c_&site=982795&ad=1237"
)

LOGO_FILE = "1xbet_logo.png"
HISTORY_FILE = "goals_sent.json"

MIN_DURATION = 5
MAX_DURATION = 60

MIN_WIDTH = 720
MAX_SIZE = 45 * 1024 * 1024

MIN_VIEWS = 10000

MAX_POSTS = 1

MAX_SEARCH_RESULTS = 15
MAX_DETAILS = 35

PROMO_BUTTON = "🔗 ورود به وب‌سایت 1xBet"


# ==========================================
# AUTOMATIC SEARCH QUERIES
# ==========================================

SEARCH_QUERIES = [
    "amazing football skills creative commons",
    "best football goals creative commons",
    "funny sports moments creative commons",
    "incredible basketball shots creative commons",
    "amazing volleyball rally creative commons",
    "unbelievable tennis shots creative commons",
    "sports trick shots creative commons",
    "football freestyle skills creative commons",
    "amazing sports highlights creative commons",
    "incredible athletic moments creative commons",
    "funny football moments creative commons",
    "best sports skills creative commons"
]

SPORTS_WORDS = [
    "football",
    "soccer",
    "basketball",
    "volleyball",
    "tennis",
    "sport",
    "sports",
    "goal",
    "goals",
    "freestyle",
    "trick shot",
    "athletic",
    "futsal",
    "فوتبال",
    "بسکتبال",
    "والیبال",
    "تنیس",
    "ورزش",
    "گل"
]

BLOCKED_WORDS = [
    "full match",
    "full game",
    "press conference",
    "interview",
    "podcast",
    "news",
    "reaction",
    "analysis",
    "live stream",
    "livestream",
    "اخبار",
    "مصاحبه",
    "تحلیل"
]


# ==========================================
# HISTORY
# ==========================================

def load_history():

    try:
        with open(
            HISTORY_FILE,
            "r",
            encoding="utf-8"
        ) as f:

            data = json.load(f)

        if isinstance(data, dict):
            return data

    except Exception:
        pass

    return {"videos": []}


def save_history(history):

    history["videos"] = list(
        dict.fromkeys(history["videos"])
    )[-5000:]

    temporary = HISTORY_FILE + ".tmp"

    with open(
        temporary,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            history,
            f,
            ensure_ascii=False,
            indent=2
        )

    os.replace(
        temporary,
        HISTORY_FILE
    )


def make_key(url):

    return hashlib.sha256(
        url.encode("utf-8")
    ).hexdigest()


# ==========================================
# YOUTUBE SEARCH
# ==========================================

def search_videos():

    candidates = []
    seen = set()

    queries = SEARCH_QUERIES.copy()

    random.shuffle(queries)

    for query in queries[:6]:

        log.info("SEARCH: %s", query)

        options = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "ignoreerrors": True,
            "socket_timeout": 15
        }

        try:

            with yt_dlp.YoutubeDL(options) as ydl:

                result = ydl.extract_info(
                    f"ytsearch{MAX_SEARCH_RESULTS}:{query}",
                    download=False
                )

            if not result:
                continue

            entries = result.get("entries") or []

            for entry in entries:

                if not entry:
                    continue

                video_id = entry.get("id")

                url = entry.get("webpage_url")

                if not url and video_id:

                    url = (
                        "https://www.youtube.com/watch?v="
                        + str(video_id)
                    )

                if not url or url in seen:
                    continue

                seen.add(url)
                candidates.append(url)

        except Exception as e:

            log.warning(
                "SEARCH FAILED: %s",
                str(e)[:180]
            )

    log.info(
        "FOUND CANDIDATES: %s",
        len(candidates)
    )

    return candidates


# ==========================================
# VIDEO DETAILS
# ==========================================

def get_video_info(url):

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "ignoreerrors": True
    }

    try:

        with yt_dlp.YoutubeDL(options) as ydl:

            return ydl.extract_info(
                url,
                download=False
            )

    except Exception as e:

        log.warning(
            "INFO ERROR: %s",
            str(e)[:150]
        )

        return None


# ==========================================
# LICENSE CHECK
# ==========================================

def license_allowed(info):

    license_name = str(
        info.get("license") or ""
    ).lower()

    return (
        "creative commons" in license_name
        or "cc by" in license_name
    )


# ==========================================
# QUALITY CHECK
# ==========================================

def has_hd_format(info):

    formats = info.get("formats") or []

    for fmt in formats:

        if fmt.get("vcodec") == "none":
            continue

        height = fmt.get("height")

        if height and height >= 720:
            return True

    return False


# ==========================================
# CONTENT FILTER
# ==========================================

def is_sports_video(info):

    title = str(
        info.get("title") or ""
    ).lower()

    description = str(
        info.get("description") or ""
    ).lower()

    if any(
        word in title
        for word in BLOCKED_WORDS
    ):
        return False

    content = title + " " + description[:1000]

    return any(
        word in content
        for word in SPORTS_WORDS
    )


def is_valid(info):

    if not isinstance(info, dict):
        return False

    if info.get("is_live"):
        return False

    if info.get("live_status") in [
        "is_live",
        "is_upcoming"
    ]:
        return False

    duration = info.get("duration")

    if duration is None:
        return False

    try:
        duration = float(duration)
    except (ValueError, TypeError):
        return False

    if not MIN_DURATION <= duration <= MAX_DURATION:
        return False

    if not is_sports_video(info):
        return False

    if not license_allowed(info):
        return False

    if not has_hd_format(info):
        return False

    views = info.get("view_count") or 0

    if views < MIN_VIEWS:
        return False

    return True


# ==========================================
# POPULARITY SCORE
# ==========================================

def popularity_score(info):

    views = int(
        info.get("view_count") or 0
    )

    likes = int(
        info.get("like_count") or 0
    )

    comments = int(
        info.get("comment_count") or 0
    )

    # Views have the highest weight.
    # Likes and comments improve ranking.

    score = (
        views
        + likes * 30
        + comments * 15
    )

    title = str(
        info.get("title") or ""
    ).lower()

    exciting_words = [
        "amazing",
        "incredible",
        "unbelievable",
        "insane",
        "best",
        "funny",
        "epic",
        "beautiful",
        "spectacular",
        "trick",
        "گل زیبا",
        "دیدنی"
    ]

    for word in exciting_words:

        if word in title:
            score *= 1.08

    return score


# ==========================================
# FIND BEST VIDEO
# ==========================================

def find_best_videos(history):

    urls = search_videos()

    used = set(
        history.get("videos", [])
    )

    results = []

    for url in urls[:MAX_DETAILS]:

        if make_key(url) in used:
            continue

        info = get_video_info(url)

        if not is_valid(info):
            continue

        info["_source_url"] = url

        info["_score"] = popularity_score(info)

        results.append(info)

        log.info(
            "CANDIDATE: %s | VIEWS: %s",
            str(info.get("title"))[:70],
            info.get("view_count")
        )

    results.sort(
        key=lambda x: x["_score"],
        reverse=True
    )

    return results


# ==========================================
# DOWNLOAD
# ==========================================

def download_video(url, folder):

    template = str(
        Path(folder) / "original.%(ext)s"
    )

    options = {
        "format": (
            "bestvideo[height>=720][height<=1080]"
            "+bestaudio/"
            "best[height>=720][height<=1080]"
        ),
        "outtmpl": template,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 2,
        "max_filesize": 150 * 1024 * 1024
    }

    try:

        with yt_dlp.YoutubeDL(options) as ydl:

            ydl.download([url])

        files = [
            p for p in Path(folder).glob("original.*")
            if p.suffix.lower() in [
                ".mp4",
                ".mkv",
                ".webm"
            ]
        ]

        if not files:
            return None

        return files[0]

    except Exception as e:

        log.warning(
            "DOWNLOAD ERROR: %s",
            str(e)[:180]
        )

        return None


# ==========================================
# FFPROBE
# ==========================================

def probe_video(path):

    command = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "stream=width,height:format=duration",
        "-of", "json",
        str(path)
    ]

    try:

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
            timeout=30
        )

        data = json.loads(result.stdout)

        stream = data["streams"][0]

        return {
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "duration": float(
                data["format"]["duration"]
            )
        }

    except Exception:
        return None


# ==========================================
# ADD LOGO
# ==========================================

def add_logo(input_file, output_file):

    if not os.path.isfile(LOGO_FILE):

        log.error(
            "MISSING LOGO: %s",
            LOGO_FILE
        )

        return False

    command = [
        "ffmpeg",
        "-y",
        "-i", str(input_file),
        "-i", LOGO_FILE,
        "-filter_complex",
        (
            "[1:v]scale=160:-1[logo];"
            "[0:v][logo]overlay="
            "main_w-overlay_w-20:20[v]"
        ),
        "-map", "[v]",
        "-map", "0:a?",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "24",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(output_file)
    ]

    try:

        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=240
        )

        return (
            os.path.exists(output_file)
            and os.path.getsize(output_file) > 0
        )

    except Exception as e:

        log.error(
            "LOGO ERROR: %s",
            str(e)[:180]
        )

        return False


# ==========================================
# CAPTION
# ==========================================

def create_caption(info):

    title = str(
        info.get("title") or "لحظه دیدنی ورزشی"
    ).strip()

    uploader = str(
        info.get("uploader") or "نامشخص"
    )

    source = str(
        info.get("webpage_url")
        or info.get("_source_url")
        or ""
    )

    caption = (
        "🔥 لحظه دیدنی ورزشی!\n\n"
        f"🎬 {title[:180]}\n\n"
        f"📹 سازنده: {uploader[:80]}\n"
        f"🔗 منبع: {source}\n"
        "📜 مجوز: Creative Commons\n\n"
        "🌍 شرط‌بندی در سطح بین‌المللی 👇"
    )

    return caption[:1024]


# ==========================================
# TELEGRAM
# ==========================================

def send_to_telegram(video_path, info):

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

    api_url = (
        f"https://api.telegram.org/bot{TOKEN}/sendVideo"
    )

    try:

        with open(video_path, "rb") as video:

            response = requests.post(
                api_url,
                data={
                    "chat_id": CHANNEL,
                    "caption": create_caption(info),
                    "supports_streaming": "true",
                    "reply_markup": json.dumps(
                        keyboard,
                        ensure_ascii=False
                    )
                },
                files={
                    "video": (
                        "sports_video.mp4",
                        video,
                        "video/mp4"
                    )
                },
                timeout=180
            )

        result = response.json()

        if response.ok and result.get("ok"):

            log.info("PUBLISHED SUCCESSFULLY")

            return True

        log.error(
            "TELEGRAM ERROR: %s",
            str(result)[:350]
        )

    except Exception as e:

        log.error(
            "SEND ERROR: %s",
            str(e)[:180]
        )

    return False


# ==========================================
# MAIN
# ==========================================

def main():

    log.info("AUTOMATIC SPORTS VIDEO BOT STARTED")

    if not DRY_RUN:

        if not TOKEN or not CHANNEL:

            raise RuntimeError(
                "TELEGRAM_TOKEN or CHANNEL_ID missing"
            )

    if not os.path.isfile(LOGO_FILE):

        raise RuntimeError(
            "1xbet_logo.png is missing"
        )

    history = load_history()

    candidates = find_best_videos(history)

    log.info(
        "VALID VIDEOS: %s",
        len(candidates)
    )

    posted = 0

    for info in candidates:

        url = info["_source_url"]

        key = make_key(url)

        log.info(
            "TRYING: %s",
            info.get("title")
        )

        with tempfile.TemporaryDirectory() as folder:

            original = download_video(
                url,
                folder
            )

            if not original:
                continue

            metadata = probe_video(original)

            if not metadata:
                continue

            if metadata["width"] < MIN_WIDTH:
                continue

            if not (
                MIN_DURATION
                <= metadata["duration"]
                <= MAX_DURATION
            ):
                continue

            output = Path(folder) / "final.mp4"

            if not add_logo(original, output):
                continue

            if output.stat().st_size > MAX_SIZE:

                log.warning("VIDEO TOO LARGE")

                continue

            if DRY_RUN:

                log.info(
                    "DRY RUN SUCCESS: %s",
                    info.get("title")
                )

                return

            if send_to_telegram(output, info):

                history["videos"].append(key)

                save_history(history)

                posted += 1

                if posted >= MAX_POSTS:
                    break

    log.info(
        "FINISHED | POSTED: %s",
        posted
    )


if __name__ == "__main__":
    main()
