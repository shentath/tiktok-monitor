import time
import json
import os
import sys
import requests
import yt_dlp
from concurrent.futures import ThreadPoolExecutor, as_completed

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
STATE_FILE = "state.json"
ACCOUNTS_FILE = "accounts.txt"
MAX_VIDEO_AGE_SECONDS = 30 * 60

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            return json.load(file)

    return {"seen": {}, "chat_id": None, "update_offset": 0}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)


def telegram_request(method, data=None):
    response = requests.post(
        f"{TELEGRAM_API}/{method}",
        json=data or {},
        timeout=30
    )
    response.raise_for_status()
    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")

    return result["result"]


def send_message(chat_id, message):
    telegram_request("sendMessage", {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True
    })
    time.sleep(2)

def check_telegram_updates(state):
    updates = telegram_request("getUpdates", {
        "offset": state.get("update_offset", 0),
        "timeout": 0
    })

    for update in updates:
        state["update_offset"] = update["update_id"] + 1

        message = update.get("message", {})
        chat = message.get("chat", {})
        text = message.get("text", "").strip()

        if chat.get("type") == "private":
            state["chat_id"] = chat["id"]

            if text.startswith("/start"):
                send_message(
                    state["chat_id"],
                    "Your TikTok monitor is connected! "
                    "I'll send you links when monitored accounts post new videos."
                )

    return state


def load_accounts():
    if not os.path.exists(ACCOUNTS_FILE):
        raise FileNotFoundError("accounts.txt was not found.")

    with open(ACCOUNTS_FILE, "r", encoding="utf-8") as file:
        accounts = [
            line.strip().lstrip("@")
            for line in file
            if line.strip() and not line.strip().startswith("#")
        ]

    return list(dict.fromkeys(accounts))


def get_latest_videos(username):
    profile_url = f"https://www.tiktok.com/@{username}"

    options = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "playlistend": 20,
        "skip_download": True,
        "ignoreerrors": True
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(profile_url, download=False)

    if not info:
        return []

    videos = []

    for entry in (info.get("entries") or []):
        if not entry:
            continue

        video_id = entry.get("id")
        if not video_id:
            continue

        url = entry.get("webpage_url") or entry.get("url")

        if not url or not str(url).startswith("http"):
            url = f"https://www.tiktok.com/@{username}/video/{video_id}"

        videos.append({
            "id": str(video_id),
            "url": url,
            "title": entry.get("title") or ""
        })

    return videos


def main():
    state = load_state()
    state = check_telegram_updates(state)

    accounts = load_accounts()

    if not state.get("chat_id"):
        print("No Telegram chat found yet. Open your bot and press Start.")
        save_state(state)
        return

    print(f"Checking {len(accounts)} TikTok accounts.")

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            executor.submit(get_latest_videos, username): username
            for username in accounts
        }

        for future in as_completed(futures):
            username = futures[future]
            print(f"Checking @{username}...")

            try:
                videos = future.result()

                if not videos:
                    print(f"No videos found for @{username}.")
                    continue

                current_ids = [video["id"] for video in videos]
                previous_ids = state["seen"].get(username)

                if previous_ids is None:
                    state["seen"][username] = current_ids
                    print(f"Saved starting videos for @{username}.")
                    continue

                previous_set = set(previous_ids)
                new_videos = [
                    video for video in videos
                    if video["id"] not in previous_set
                ]

                for video in reversed(new_videos):
                    message = f"New TikTok video from @{username}\n{video['url']}"
                    send_message(state["chat_id"], message)
                    print(f"Sent: {video['url']}")
                    
                state["seen"][username] = list(
                    dict.fromkeys(current_ids + previous_ids)
                )[:200]

            except Exception as error:
                print(f"Error checking @{username}: {error}")

    save_state(state)
    print("Monitoring run finished.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Bot stopped: {error}")
        sys.exit(1)
