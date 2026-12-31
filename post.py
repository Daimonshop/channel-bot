import os
import re
import json
import time
import hashlib
import logging
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone

import requests
import yt_dlp


# =====================================
# CONFIG
# =====================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("football-goals")

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
CHANNEL = os.getenv("CHANNEL_ID", "").strip()

DRY_RUN = os.getenv(
    "DRY_RUN", "false"
).lower() == "true"

PROMO_URL = os.getenv(
    "PROMO_URL",
    "https://refpa-78460.com/L?tag=d_982795m_1237c_&site=982795&ad=1237"
)

PROMO_BUTTON = "🔗 ورود به وب‌سایت 1xBet"

PROMO_TEXT = "🌍 شرط‌بندی در سطح بین‌المللی 👇"

HISTORY_FILE = "goals_sent.json"

LOGO_FILE = "1xbet_logo.png"

MAX_POSTS = 1

MIN_DURATION = 5
MAX_DURATION = 45

MAX_VIDEO_SIZE = 45 * 1024 * 1024

MIN_WIDTH = 720

API = f"https://api.telegram.org/bot{TOKEN}/"


# =====================================
# VIDEO SOURCES
# =====================================

# Only use video sources where you have
# permission to download and republish clips.
#
# Add direct video URLs to this list or
# provide them through GOAL_VIDEO_URLS.
#
# GOAL_VIDEO_URLS accepts URLs separated
# by newlines.

VIDEO_URLS = []


def get_video_urls():

    urls = list(VIDEO_URLS)

    extra = os.getenv(
        "GOAL_VIDEO_URLS", ""
    )

    for line in extra.splitlines():

        url = line.strip()

        if url.startswith(
            ("https://", "http://")
        ):
            urls.append(url)

    return list(dict.fromkeys(urls))


# =====================================
# HISTORY
# =====================================

def load_history():

    try:

        with open(
            HISTORY_FILE,
            encoding="utf-8"
        ) as f:

            data = json.load(f)

        if isinstance(data, dict):
            return data

    except (OSError, ValueError):
        pass

    return {
        "videos": []
    }


def save_history(history):

    history["videos"] = list(
        dict.fromkeys(
            history.get("videos", [])
        )
    )[-5000:]

    temp = HISTORY_FILE + ".tmp"

    with open(
        temp,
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
        temp,
        HISTORY_FILE
    )


def video_key(value):

    return hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()


# =====================================
# VIDEO METADATA
# =====================================

def extract_info(url):

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "ignoreerrors": False
    }

    try:

        with yt_dlp.YoutubeDL(options) as ydl:

            info = ydl.extract_info(
                url,
                download=False
            )

        if not isinstance(info, dict):
            return None

        return info

    except Exception as e:

        log.warning(
            "METADATA ERROR: %s",
            str(e)[:200]
        )

        return None


def is_valid_video(info):

    if not info:
        return False

    duration = info.get("duration")

    width = info.get("width")

    if duration is None:
        return False

    try:

        duration = float(duration)

    except (TypeError, ValueError):
        return False

    if not MIN_DURATION <= duration <= MAX_DURATION:
        return False

    if width is not None:

        try:

            if int(width) < MIN_WIDTH:
                return False

        except (TypeError, ValueError):
            return False

    title = str(
        info.get("title") or ""
    ).lower()

    keywords = [
        "goal",
        "goals",
        "golazo",
        "wondergoal",
        "amazing goal",
        "beautiful goal",
        "گل",
        "سوپرگل",
        "گل زیبا",
        "گل دیدنی"
    ]

    if not any(
        word in title
        for word in keywords
    ):
        return False

    return True


# =====================================
# DOWNLOAD VIDEO
# =====================================

def download_video(url, directory):

    output = str(
        Path(directory) / "original.%(ext)s"
    )

    options = {
        "format": (
            "bestvideo[height>=720][ext=mp4]"
            "+bestaudio[ext=m4a]/"
            "best[height>=720][ext=mp4]/"
            "best[ext=mp4]"
        ),
        "outtmpl": output,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": MAX_VIDEO_SIZE,
        "retries": 2
    }

    try:

        with yt_dlp.YoutubeDL(options) as ydl:

            ydl.download([url])

        files = list(
            Path(directory).glob("original.*")
        )

        files = [
            f for f in files
            if f.suffix.lower() == ".mp4"
        ]

        if not files:
            return None

        path = files[0]

        if path.stat().st_size > MAX_VIDEO_SIZE:
            return None

        return path

    except Exception as e:

        log.warning(
            "DOWNLOAD ERROR: %s",
            str(e)[:200]
        )

        return None


# =====================================
# VIDEO QUALITY CHECK
# =====================================

def probe_video(path):

    command = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries",
        "stream=width,height",
        "-show_entries",
        "format=duration",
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

        data = json.loads(
            result.stdout
        )

        stream = data["streams"][0]

        width = int(
            stream["width"]
        )

        height = int(
            stream["height"]
        )

        duration = float(
            data["format"]["duration"]
        )

        return {
            "width": width,
            "height": height,
            "duration": duration
        }

    except Exception as e:

        log.warning(
            "FFPROBE ERROR: %s",
            str(e)[:150]
        )

        return None


# =====================================
# ADD 1XBET LOGO TO VIDEO
# =====================================

def add_logo_to_video(input_path, output_path):

    if not os.path.isfile(LOGO_FILE):

        log.error(
            "LOGO FILE NOT FOUND: %s",
            LOGO_FILE
        )

        return False

    command = [
        "ffmpeg",
        "-y",
        "-i", str(input_path),
        "-i", LOGO_FILE,
        "-filter_complex",
        (
            "[1:v]scale=180:-1[logo];"
            "[0:v][logo]overlay=20:20[v]"
        ),
        "-map", "[v]",
        "-map", "0:a?",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        str(output_path)
    ]

    try:

        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=180
        )

        return (
            os.path.isfile(output_path)
            and os.path.getsize(output_path) > 0
        )

    except Exception as e:

        log.error(
            "FFMPEG ERROR: %s",
            str(e)[:200]
        )

        return False


# =====================================
# CAPTION
# =====================================

def build_caption(title):

    title = re.sub(
        r"\s+",
        " ",
        title
    ).strip()

    footer = (
        "\n\n"
        + PROMO_TEXT
        + "\n#گل_زیبا #فوتبال"
    )

    available = 1024 - len(footer)

    if len(title) > available:

        title = (
            title[:available - 1]
            + "…"
        )

    return title + footer


# =====================================
# TELEGRAM
# =====================================

def send_video(path, title):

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

    try:

        with open(path, "rb") as video:

            response = requests.post(
                API + "sendVideo",
                data={
                    "chat_id": CHANNEL,
                    "caption": build_caption(title),
                    "supports_streaming": "true",
                    "reply_markup": json.dumps(
                        keyboard,
                        ensure_ascii=False
                    )
                },
                files={
                    "video": (
                        "goal.mp4",
                        video,
                        "video/mp4"
                    )
                },
                timeout=120
            )

        result = response.json()

        if response.ok and result.get("ok"):

            log.info(
                "VIDEO PUBLISHED SUCCESSFULLY"
            )

            return True

        log.error(
            "TELEGRAM ERROR: %s",
            str(result)[:400]
        )

    except Exception as e:

        log.error(
            "SEND ERROR: %s",
            str(e)[:200]
        )

    return False


# =====================================
# MAIN
# =====================================

def main():

    log.info(
        "START: FOOTBALL GOALS VIDEO BOT"
    )

    if not DRY_RUN and (
        not TOKEN or not CHANNEL
    ):
        raise RuntimeError(
            "Missing Telegram credentials"
        )

    history = load_history()

    old_keys = set(
        history.get("videos", [])
    )

    urls = get_video_urls()

    log.info(
        "VIDEO CANDIDATES: %s",
        len(urls)
    )

    posted = 0

    for url in urls:

        info = extract_info(url)

        if not is_valid_video(info):
            continue

        identifier = str(
            info.get("id") or url
        )

        key = video_key(
            identifier
        )

        if key in old_keys:
            continue

        title = str(
            info.get("title") or "گل دیدنی فوتبال"
        )

        with tempfile.TemporaryDirectory() as temp:

            original = download_video(
                url,
                temp
            )

            if original is None:
                continue

            quality = probe_video(
                original
            )

            if not quality:
                continue

            if quality["width"] < MIN_WIDTH:
                continue

            if not (
                MIN_DURATION
                <= quality["duration"]
                <= MAX_DURATION
            ):
                continue

            output = Path(temp) / "goal_final.mp4"

            if not add_logo_to_video(
                original,
                output
            ):
                continue

            if output.stat().st_size > MAX_VIDEO_SIZE:
                continue

            log.info(
                "PREVIEW: %s",
                title
            )

            if DRY_RUN:

                log.info(
                    "DRY RUN: VIDEO READY"
                )

                break

            if send_video(output, title):

                history["videos"].append(key)

                save_history(history)

                posted += 1

                if posted >= MAX_POSTS:
                    break

    log.info(
        "FINAL RESULT: posted=%s",
        posted
    )


if __name__ == "__main__":
    main()
