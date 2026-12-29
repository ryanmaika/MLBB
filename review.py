
import os
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ACTION = os.environ["REVIEW_ACTION"]       # "approve" atau "reject"
VIDEO_ID = os.environ["REVIEW_VIDEO_ID"]
CHAT_ID = os.environ["REVIEW_CHAT_ID"]
MESSAGE_ID = os.environ["REVIEW_MESSAGE_ID"]

YOUTUBE_CLIENT_ID = os.environ["YOUTUBE_CLIENT_ID"]
YOUTUBE_CLIENT_SECRET = os.environ["YOUTUBE_CLIENT_SECRET"]
YOUTUBE_REFRESH_TOKEN = os.environ["YOUTUBE_REFRESH_TOKEN"]
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]


def get_youtube_client():
    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
    )
    return build("youtube", "v3", credentials=creds)


def main():
    youtube = get_youtube_client()

    if ACTION == "approve":
        youtube.videos().update(
            part="status",
            body={
                "id": VIDEO_ID,
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                },
            },
        ).execute()
        status_text = f"✅ *APPROVED!* Video sudah langsung *PUBLIC* di YouTube:\nhttps://youtu.be/{VIDEO_ID}"

    elif ACTION == "reject":
        try:
            youtube.videos().delete(id=VIDEO_ID).execute()
            status_text = f"❌ *REJECTED!* Video `{VIDEO_ID}` berhasil dihapus dari YouTube."
        except Exception:
            # Fallback jika scope token tidak mengizinkan delete: batalkan jadwal publishAt
            youtube.videos().update(
                part="status",
                body={
                    "id": VIDEO_ID,
                    "status": {
                        "privacyStatus": "private",
                        "selfDeclaredMadeForKids": False,
                    },
                },
            ).execute()
            status_text = f"❌ *REJECTED!* Jadwal tayang dibatalkan (video `{VIDEO_ID}` tetap Private selamanya)."
    else:
        return

    # Hapus tombol di pesan lama agar tidak diklik dua kali
    requests.post(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/editMessageReplyMarkup",
        json={"chat_id": CHAT_ID, "message_id": int(MESSAGE_ID), "reply_markup": {"inline_keyboard": []}},
        timeout=15,
    )

    # Kirim balasan konfirmasi ke Telegram
    requests.post(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
        json={
            "chat_id": CHAT_ID,
            "reply_to_message_id": int(MESSAGE_ID),
            "text": status_text,
            "parse_mode": "Markdown",
        },
        timeout=15,
    )


if __name__ == "__main__":
    main()
