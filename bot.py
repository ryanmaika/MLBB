import os
import json
import time
import random
import asyncio
import subprocess
import shutil
import datetime
import requests
import cv2
import easyocr
import numpy as np
import edge_tts
from scipy.io import wavfile
from google import genai
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from concurrent.futures import ThreadPoolExecutor

# --- KONFIGURASI ENV / SECRETS (DISESUAIKAN DENGAN GITHUB SECRETS ANDA) ---
YT_CHANNEL_ID = os.environ["YT_CHANNEL_ID"]
YOUTUBE_CLIENT_ID = os.environ["YOUTUBE_CLIENT_ID"]
YOUTUBE_CLIENT_SECRET = os.environ["YOUTUBE_CLIENT_SECRET"]
YOUTUBE_REFRESH_TOKEN = os.environ["YOUTUBE_REFRESH_TOKEN"]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TG_BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

# Secrets Media Sosial (Cross-Post)
BSKY_HANDLE = os.environ.get("BSKY_HANDLE", "")
BSKY_APP_PASSWORD = os.environ.get("BSKY_APP_PASSWORD", "")
THREADS_USER_ID = os.environ.get("THREADS_USER_ID", "")
THREADS_ACCESS_TOKEN = os.environ.get("THREADS_ACCESS_TOKEN", "")
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")
FB_ACCESS_TOKEN = os.environ.get("FB_ACCESS_TOKEN", "")
YT_COOKIES = os.environ.get("YT_COOKIES", "")
YT_PROXY = os.environ.get("YT_PROXY", "").strip()

HISTORY_FILE = "history.json"
COPY_FILE = "copywriting.json"
FONT_PATH = "assets/Montserrat-ExtraBold.ttf"
SFX_PATH = "assets/whoosh.mp3"
COOKIES_FILE = "cookies.txt"
COOKIES_OK_MARKER = ".cookies_ok"
FB_GRAPH_VERSION = "v27.0"

CLIP_MIN_DUR = 22           # Durasi minimal per klip (detik)
CLIP_MAX_DUR = 28           # Durasi maksimal per klip (total 3 klip = 66-84 detik)
MIN_GAP_SEC = 45            # Jarak minimal antar klip
KEYWORDS = {"SAVAGE": 4, "MANIAC": 3, "TRIPLE KILL": 2, "LEGENDARY": 1}
YT_AUTH_COOKIE_NAMES = {
    "LOGIN_INFO",
    "SAPISID",
    "__Secure-1PSID",
    "__Secure-3PSID",
    "__Secure-1PSIDTS",
    "__Secure-3PSIDTS",
}


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def escape_ffmpeg_text(text):
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "")
        .replace('"', "")
        .replace("%", "\\%")
    )


def send_telegram_alert(message):
    if not (TG_BOT_TOKEN and TG_CHAT_ID):
        return
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": message},
            timeout=15,
        )
        print(f"Alert Telegram status: {res.status_code}")
    except Exception as e:
        print(f"Gagal mengirim alert Telegram: {e}")


def prepare_cookies_file(path=COOKIES_FILE):
    using_existing_file = os.path.exists(path) and os.path.getsize(path) > 0
    if using_existing_file:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    elif YT_COOKIES and YT_COOKIES.strip():
        raw = YT_COOKIES
    else:
        print("WARNING: cookies.txt maupun YT_COOKIES kosong; yt-dlp akan berjalan tanpa cookie.")
        return None

    has_bom = raw.startswith("\ufeff")
    cleaned = (
        raw.lstrip("\ufeff")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )
    lines = cleaned.splitlines()
    first_line = lines[0].strip() if lines else ""
    has_header = first_line.startswith("#") and "Cookie File" in first_line

    if not has_header:
        cleaned = "# Netscape HTTP Cookie File\n" + cleaned
        lines = cleaned.splitlines()
        print("INFO: Header Netscape tidak ditemukan; ditambahkan otomatis ke cookies.txt.")

    cookie_lines = [
        line for line in lines
        if line.strip() and (not line.startswith("#") or line.startswith("#HttpOnly_"))
    ]
    valid_rows = [line for line in cookie_lines if line.count("\t") >= 6]

    if not valid_rows:
        msg = (
            "⚠️ Bot MLBB gagal di [2/8]: format YT_COOKIES tidak valid "
            "(tidak ditemukan baris format Netscape bertab minimal 7 kolom). "
            "Ekspor ulang cookies.txt dan perbarui GitHub Secret YT_COOKIES."
        )
        send_telegram_alert(msg)
        raise RuntimeError(msg)

    found_auth = set()
    for line in valid_rows:
        parts = line.split("\t")
        if len(parts) >= 7 and "youtube.com" in parts[0] and parts[5] in YT_AUTH_COOKIE_NAMES:
            found_auth.add(parts[5])

    source_label = "file workflow" if using_existing_file else "env YT_COOKIES"
    print(
        f"INFO: {path} siap dari {source_label} ({len(valid_rows)} baris valid, "
        f"cookie sesi YouTube: {sorted(found_auth) if found_auth else 'tidak ada'})."
    )
    if not found_auth:
        print(
            "WARNING: Cookie login YouTube tidak terdeteksi di YT_COOKIES. "
            "Pastikan ekspor dilakukan saat sudah login ke YouTube."
        )
    elif "__Secure-1PSIDTS" not in found_auth:
        print(
            "WARNING: Token __Secure-1PSIDTS tidak ditemukan di cookies.txt; "
            "sesi YouTube mungkin lebih cepat ter-rotate."
        )

    # Pertahankan file asli dari workflow agar hash awal (.cookies_before.sha256) tidak berubah
    if (not using_existing_file) or (not has_header) or has_bom:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(cleaned + "\n")

    return path


# 0. RANDOM DELAY JAM UPLOAD (DILEWATI JIKA TES MANUAL WORKFLOW_DISPATCH)
def apply_random_delay():
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    if event_name == "workflow_dispatch":
        print("[0/8] Mode tes manual terdeteksi, random delay dilewati.")
        return
    delay_sec = random.randint(60, 420)  # Jeda acak 1-7 menit agar hemat kuota Actions
    print(f"[0/8] Menunggu random delay {delay_sec // 60} menit {delay_sec % 60} detik agar jam upload alami...")
    time.sleep(delay_sec)


# 1. PILIH VIDEO SUMBER (10-30 MENIT) + AUTO-RESET LOOP
def pick_source_video(history):
    print("[1/8] Mengambil daftar video dari channel...")
    channel_url = f"https://www.youtube.com/channel/{YT_CHANNEL_ID}/videos"
    cmd = ["yt-dlp", "--flat-playlist", "--dump-json", channel_url]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)

    candidates = []
    for line in res.stdout.strip().splitlines():
        info = json.loads(line)
        dur = info.get("duration") or 0
        title = info.get("title", "")
        if 600 <= dur <= 1800 and any(k in title.lower() for k in ["mlbb", "mobile legends"]):  # 10 sampai 30 menit
            candidates.append({"id": info["id"], "title": info.get("title", "MLBB Gameplay"), "duration": dur})

    if not candidates:
        raise RuntimeError("Tidak ada video berdurasi 10-30 menit di channel.")

    unprocessed = [v for v in candidates if v["id"] not in history["processed_ids"]]

    if not unprocessed:
        print("Stok video habis! Mereset history.json dan masuk ke cycle berikutnya...")
        history["processed_ids"] = []
        history["cycle"] = history.get("cycle", 1) + 1
        unprocessed = candidates

    chosen = random.choice(unprocessed)
    print(f"Video terpilih (Cycle {history['cycle']}): {chosen['title']} ({chosen['id']})")
    return chosen


def _run_yt_dlp(cmd):
    output_lines = []
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    if proc.stdout:
        for line in proc.stdout:
            print(line, end="", flush=True)
            output_lines.append(line)
    proc.wait()
    return proc.returncode, "".join(output_lines).lower()


def _is_warp_proxy(proxy_url):
    return bool(proxy_url) and ("127.0.0.1:40000" in proxy_url or "localhost:40000" in proxy_url)


def _reconnect_cloudflare_warp(proxy_url, max_checks=10):
    if not _is_warp_proxy(proxy_url) or not shutil.which("warp-cli"):
        return False

    print("INFO: Memutus dan menyambungkan ulang Cloudflare WARP untuk mencoba rute IP baru...")
    subprocess.run(
        ["warp-cli", "--accept-tos", "disconnect"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    time.sleep(2)
    subprocess.run(
        ["warp-cli", "--accept-tos", "connect"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )

    for _ in range(max_checks):
        res = subprocess.run(
            [
                "curl", "-fsS", "--max-time", "5",
                "--socks5-hostname", "127.0.0.1:40000",
                "https://www.cloudflare.com/cdn-cgi/trace",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        trace = res.stdout or ""
        if "warp=on" in trace or "warp=plus" in trace:
            for line in trace.splitlines():
                if line.startswith(("ip=", "warp=", "loc=")):
                    print(f"WARP: {line}")
            return True
        time.sleep(2)

    print("WARNING: Cloudflare WARP belum kembali aktif setelah reconnect.")
    return False


def download_video(video_id, out_path="source.mp4", video_title=""):
    print("[2/8] Mengunduh video sumber (maks 720p)...")
    url = f"https://www.youtube.com/watch?v={video_id}"
    label_video = f"{video_title} ({video_id})" if video_title else video_id

    # Hapus penanda lama jika ada agar gagal download tidak pernah memicu update secret
    if os.path.exists(COOKIES_OK_MARKER):
        try:
            os.remove(COOKIES_OK_MARKER)
        except OSError:
            pass

    cmd_base = [
        "yt-dlp",
        "--js-runtimes", "node",
        "--remote-components", "ejs:github",
        "-f", "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "--merge-output-format", "mp4",
        "-o", out_path,
        "--force-overwrites",
    ]
    if YT_PROXY:
        cmd_base += ["--proxy", YT_PROXY]
        print(f"INFO: Menggunakan proxy: {YT_PROXY}")

    def _is_retryable_block(log_text):
        return (
            "sign in to confirm" in log_text
            or "cookies are no longer valid" in log_text
            or "http error 403" in log_text
        )

    # Jika proxy aktif (Cloudflare WARP), coba tanpa cookies terlebih dahulu
    if YT_PROXY:
        max_attempts = 3 if (_is_warp_proxy(YT_PROXY) and shutil.which("warp-cli")) else 1
        last_returncode = 1

        for attempt in range(1, max_attempts + 1):
            print(f"INFO: Percobaan {attempt}/{max_attempts} via proxy tanpa cookies...")
            returncode, combined = _run_yt_dlp(cmd_base + [url])
            last_returncode = returncode

            if returncode == 0:
                if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
                    msg = f"⚠️ Bot MLBB gagal di [2/8]: file {out_path} tidak terbentuk atau kosong."
                    send_telegram_alert(msg)
                    raise FileNotFoundError(msg)
                return out_path

            if _is_retryable_block(combined) and attempt < max_attempts:
                print("WARNING: Terdeteksi blokir YouTube lewat WARP; mencoba reconnect untuk ganti rute...")
                if not _reconnect_cloudflare_warp(YT_PROXY):
                    break
                continue

            if not _is_retryable_block(combined):
                msg = (
                    f"⚠️ Bot MLBB gagal di [2/8] saat mengunduh {label_video}: "
                    f"yt-dlp exit code {returncode}."
                )
                send_telegram_alert(msg)
                raise RuntimeError(msg)

        print("WARNING: Percobaan tanpa cookies via proxy gagal; mencoba fallback dengan cookies.txt...")

    cookies_path = prepare_cookies_file(COOKIES_FILE)
    if YT_PROXY and not cookies_path:
        msg = (
            f"⚠️ Bot MLBB gagal di [2/8] saat mengunduh {label_video}:\n"
            f"Terkena blokir bot YouTube lewat Cloudflare WARP (exit code {last_returncode}) "
            "dan tidak ada YT_COOKIES cadangan.\n"
            "Pertimbangkan self-hosted runner atau Static Residential (ISP) Proxy."
        )
        send_telegram_alert(msg)
        raise RuntimeError(msg)

    cmd = list(cmd_base)
    if cookies_path:
        cmd += ["--cookies", cookies_path]
    cmd.append(url)

    returncode, combined = _run_yt_dlp(cmd)

    if returncode != 0:
        if "cookies are no longer valid" in combined:
            msg = (
                f"⚠️ Bot MLBB gagal di [2/8] saat mengunduh {label_video}:\n"
                "YT_COOKIES sudah expired atau di-rotate YouTube.\n"
                "Solusi: ekspor ulang cookies.txt dari mode Incognito (youtube.com/robots.txt) "
                "lalu perbarui GitHub Secret YT_COOKIES."
            )
            send_telegram_alert(msg)
            raise RuntimeError(msg)

        if "sign in to confirm" in combined:
            msg = (
                f"⚠️ Bot MLBB gagal di [2/8] saat mengunduh {label_video}:\n"
                "Terkena blokir bot YouTube (Sign in to confirm you're not a bot).\n"
                "Cek validitas YT_COOKIES di GitHub Secrets atau pertimbangkan "
                "self-hosted runner / proxy residential."
            )
            send_telegram_alert(msg)
            raise RuntimeError(msg)

        msg = (
            f"⚠️ Bot MLBB gagal di [2/8] saat mengunduh {label_video}: "
            f"yt-dlp exit code {returncode}."
        )
        send_telegram_alert(msg)
        raise RuntimeError(msg)

    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        msg = f"⚠️ Bot MLBB gagal di [2/8]: file {out_path} tidak terbentuk atau kosong."
        send_telegram_alert(msg)
        raise FileNotFoundError(msg)

    # Tandai download berhasil agar step YAML menyimpan balik cookies.txt jika diperbarui YouTube
    if cookies_path and os.path.exists(cookies_path) and os.path.getsize(cookies_path) > 0:
        with open(COOKIES_OK_MARKER, "w", encoding="utf-8") as f:
            f.write("ok\n")
        print(f"INFO: Download sukses, penanda {COOKIES_OK_MARKER} dibuat untuk sinkronisasi YT_COOKIES.")

    return out_path


# 2. DETEKSI MOMEN HYBRID (OCR + FALLBACK AUDIO SPIKE) + DURASI KLIP ACAK
def detect_moments(video_path, cycle=1):
    print("[3/8] Memindai banner MLBB (OCR) & Audio Spike...")
    reader = easyocr.Reader(["en"], gpu=False, verbose=False)
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    total_secs = int(total_frames / fps)

    ocr_moments = []
    for sec in range(30, max(31, total_secs - 30), 2):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(sec * fps))
        ret, frame = cap.read()
        if not ret:
            continue
        h, w, _ = frame.shape
        roi = frame[int(h * 0.08):int(h * 0.35), int(w * 0.25):int(w * 0.75)]
        texts = reader.readtext(roi, detail=0)
        joined = " ".join(texts).upper()

        for kw, priority in KEYWORDS.items():
            if kw in joined:
                if all(abs(sec - m["sec"]) >= MIN_GAP_SEC for m in ocr_moments):
                    ocr_moments.append({"sec": sec, "label": kw, "priority": priority})
                break
    cap.release()

    if len(ocr_moments) < 3:
        print(f"OCR menemukan {len(ocr_moments)} momen. Melengkapi dengan Audio Spike...")
        wav_path = "temp_audio.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", wav_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
        )
        sr, data = wavfile.read(wav_path)
        energies = []
        for s in range(30, max(31, (len(data) // sr) - 30)):
            chunk = data[s * sr:(s + 1) * sr].astype(np.float64)
            energies.append((s, float(np.sqrt(np.mean(chunk ** 2)))))
        energies.sort(key=lambda x: x[1], reverse=True)

        for sec, _ in energies:
            if all(abs(sec - m["sec"]) >= MIN_GAP_SEC for m in ocr_moments):
                ocr_moments.append({"sec": sec, "label": "TEAMFIGHT", "priority": 0})
            if len(ocr_moments) >= 3:
                break

    ocr_moments.sort(key=lambda x: x["priority"], reverse=True)
    top3 = ocr_moments[:3]
    top3.sort(key=lambda x: x["priority"])  # Klip 3 = priority tertinggi

    offset_shift = ((cycle - 1) * 3) % 9
    for m in top3:
        dur = random.randint(CLIP_MIN_DUR, CLIP_MAX_DUR)
        m["duration"] = dur
        m["start"] = max(0, min(total_secs - dur, m["sec"] - (dur // 2) + offset_shift))

    return top3


# 3. GENERATE COPYWRITING ALAMI (GEMINI API + FALLBACK)
def generate_copywriting(video_title, moments, history):
    print("[4/8] Membuat teks hook, voiceover & komentar alami...")
    fallback = load_json(COPY_FILE)
    top_label = moments[-1]["label"]

    if GEMINI_API_KEY:
        try:
            client = genai.Client(api_key=GEMINI_API_KEY)
            prompt = f"""
Kamu adalah kreator konten Mobile Legends (MLBB) Indonesia yang santai, asik, dan ngobrol kayak di tongkrongan.
Judul gameplay sumber: "{video_title}"
Momen puncak di klip ke-3: {top_label}

Tugas: Buat JSON persis dengan key berikut:
- "vo_intro": Kalimat voiceover pembuka 3-5 detik (maksimal 15 kata) yang bikin penonton penasaran nunggu klip ke-3.
- "hook_top": Teks judul besar di atas video (maksimal 5 kata, huruf kapital, tanpa emoji).
- "comment_bait": Pertanyaan singkat di bawah video pemicu komentar (maksimal 8 kata, tanpa emoji).
- "first_comment": Komentar pertama natural di kolom komentar YouTube (boleh pakai 1 emoji wajar).
- "cta_end": Ajakan subscribe santai untuk 5 detik terakhir (maksimal 7 kata, tanpa emoji).
- "yt_title": Judul YouTube Shorts menarik (maksimal 70 karakter, tambahkan #mlbb #shorts).

ATURAN WAJIB:
- DILARANG pakai kata kaku/AI: "Saksikanlah", "Luar biasa", "Sangat memukau", "Mari kita lihat", "Jangan lupa untuk", "Halo semuanya".
- Hindari mengulang pola dari hook terakhir ini: {history.get("recent_hooks", [])[-10:]}
- Hindari mengulang pola dari komentar terakhir ini: {history.get("recent_comments", [])[-10:]}
- Balas HANYA dengan JSON valid tanpa markdown.
"""
            resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
            raw = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
            return json.loads(raw)
        except Exception as e:
            print(f"Gemini API gagal/limit ({e}), menggunakan copywriting.json...")

    return {
        "vo_intro": random.choice(fallback["vo_intro"]),
        "hook_top": random.choice(fallback["hook_top"]),
        "comment_bait": random.choice(fallback["comment_bait"]),
        "first_comment": random.choice(fallback["first_comment"]),
        "cta_end": random.choice(fallback["cta_end"]),
        "yt_title": f"{random.choice(fallback['hook_top']).title()}! #mlbb #shorts",
    }


# 4. VOICEOVER GADIS (EDGE-TTS)
async def create_voiceover(text, out_path="vo_intro.mp3"):
    communicate = edge_tts.Communicate(text, voice="id-ID-GadisNeural", rate="+5%")
    await communicate.save(out_path)
    return out_path


# 5. RENDER KOMPILASI 9:16 + OVERLAY + TRANSISI DINAMIS + VO GADIS
def render_compilation(video_path, moments, copy, vo_path, final_out="final_short.mp4"):
    total_dur = sum(m["duration"] for m in moments)
    print(f"[5/8] Merender 3 klip (total {total_dur} detik) + transisi + overlay + suara Gadis...")
    font_arg = f":fontfile='{FONT_PATH}'" if os.path.exists(FONT_PATH) else ""
    hook_txt = escape_ffmpeg_text(copy["hook_top"].upper())
    bait_txt = escape_ffmpeg_text(copy["comment_bait"])
    cta_txt = escape_ffmpeg_text(copy["cta_end"])

    clip_files = []
    for idx, m in enumerate(moments, start=1):
        out_clip = f"clip_{idx}.mp4"
        dur = m["duration"]
        badge = f"KLIP {idx}/3" if idx < 3 else "KLIP 3/3 (TERGILA!)"

        if idx == 3:
            bottom_draw = (
                f"drawtext=text='{bait_txt}'{font_arg}:fontcolor=white:fontsize=42:borderw=4:bordercolor=black"
                f":x=(w-text_w)/2:y=1520:enable='lt(t,{dur - 6})',"
                f"drawtext=text='{cta_txt}'{font_arg}:fontcolor=yellow:fontsize=44:borderw=4:bordercolor=black"
                f":x=(w-text_w)/2:y=1520:enable='gte(t,{dur - 6})'"
            )
        else:
            bottom_draw = (
                f"drawtext=text='{bait_txt}'{font_arg}:fontcolor=white:fontsize=42:borderw=4:bordercolor=black"
                f":x=(w-text_w)/2:y=1520"
            )

        fade_in = ",fade=t=in:st=0:d=0.15:color=white" if idx > 1 else ""

        vf = (
            f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:10[bg];"
            f"[0:v]scale=1080:-1[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
            f"drawtext=text='{hook_txt}'{font_arg}:fontcolor=yellow:fontsize=54:borderw=5:bordercolor=black:x=(w-text_w)/2:y=220,"
            f"drawtext=text='{badge}'{font_arg}:fontcolor=white:fontsize=38:box=1:boxcolor=red@0.85:boxborderw=12:x=(w-text_w)/2:y=320,"
            f"{bottom_draw}{fade_in}[v]"
        )

        cmd = [
            "ffmpeg", "-y", "-ss", str(m["start"]), "-i", video_path, "-t", str(dur),
            "-filter_complex", vf, "-map", "[v]", "-map", "0:a",
            "-r", "60", "-c:v", "libx264", "-preset", "fast", "-crf", "19",
            "-c:a", "aac", "-b:a", "192k", out_clip
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        clip_files.append(out_clip)

    with open("concat_list.txt", "w") as f:
        for cf in clip_files:
            f.write(f"file '{cf}'\n")

    merged = "merged.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "concat_list.txt", "-c", "copy", merged],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )

    sfx1_ms = moments[0]["duration"] * 1000
    sfx2_ms = (moments[0]["duration"] + moments[1]["duration"]) * 1000

    inputs = ["-i", merged, "-i", vo_path]
    if os.path.exists(SFX_PATH):
        inputs += ["-i", SFX_PATH]
        af = (
            "[0:a]volume='if(lt(t,5),0.3,1.0)':eval=frame[bg_a];"
            "[1:a]volume=1.4[vo_a];"
            f"[2:a]adelay={sfx1_ms}|{sfx1_ms},volume=0.8[sfx1];"
            f"[2:a]adelay={sfx2_ms}|{sfx2_ms},volume=0.8[sfx2];"
            "[bg_a][vo_a][sfx1][sfx2]amix=inputs=4:duration=first:normalize=0[aout]"
        )
    else:
        af = (
            "[0:a]volume='if(lt(t,5),0.3,1.0)':eval=frame[bg_a];"
            "[1:a]volume=1.4[vo_a];"
            "[bg_a][vo_a]amix=inputs=2:duration=first:normalize=0[aout]"
        )

    cmd_final = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", af, "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", final_out
    ]
    subprocess.run(cmd_final, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return final_out


# 6. UPLOAD YOUTUBE (PUBLIC LANGSUNG) + AUTO-KOMENTAR PERTAMA + CEK STATUS RESPON
def upload_and_comment(video_file, copy):
    print("[6/8] Mengunggah ke YouTube (Status: Public)...")
    creds = Credentials(
        token=None,
        refresh_token=YOUTUBE_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YOUTUBE_CLIENT_ID,
        client_secret=YOUTUBE_CLIENT_SECRET,
    )
    youtube = build("youtube", "v3", credentials=creds)

    publish_time = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    body = {
        "snippet": {
            "title": copy["yt_title"][:100],
            "description": f"{copy['comment_bait']}\n\n#mlbb #mobilelegends #mlbbindonesia #shorts",
            "tags": ["mlbb", "mobile legends", "mlbb shorts", "mlbb gameplay"],
            "categoryId": "20",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(video_file, mimetype="video/mp4", resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    video_id = resp["id"]
    actual_privacy = str(resp.get("status", {}).get("privacyStatus", "unknown")).lower()
    print(f"INFO: Video terunggah ({video_id}) dengan status aktual YouTube: {actual_privacy}")

    try:
        youtube.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": copy["first_comment"]}},
                }
            },
        ).execute()
    except Exception as e:
        print(f"Gagal kirim komentar pertama (dilewati): {e}")

    return video_id, publish_time, actual_privacy


# 7. CROSS-POST PARALEL KE BLUESKY, THREADS, & FACEBOOK PAGE
def post_to_bluesky(caption, yt_url):
    if not (BSKY_HANDLE and BSKY_APP_PASSWORD):
        return "Skip (Secret kosong)"
    try:
        session = requests.post(
            "https://bsky.social/xrpc/com.atproto.server.createSession",
            json={"identifier": BSKY_HANDLE, "password": BSKY_APP_PASSWORD},
            timeout=15,
        )
        session.raise_for_status()
        data = session.json()
        did, jwt = data["did"], data["accessJwt"]

        prefix = f"{caption}\n\n"
        full_text = f"{prefix}{yt_url}"
        byte_start = len(prefix.encode("utf-8"))
        byte_end = byte_start + len(yt_url.encode("utf-8"))

        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        record = {
            "$type": "app.bsky.feed.post",
            "text": full_text,
            "createdAt": now_iso,
            "facets": [
                {
                    "index": {"byteStart": byte_start, "byteEnd": byte_end},
                    "features": [{"$type": "app.bsky.richtext.facet#link", "uri": yt_url}],
                }
            ],
        }
        res = requests.post(
            "https://bsky.social/xrpc/com.atproto.repo.createRecord",
            headers={"Authorization": f"Bearer {jwt}"},
            json={"repo": did, "collection": "app.bsky.feed.post", "record": record},
            timeout=15,
        )
        res.raise_for_status()
        return "Berhasil"
    except Exception as e:
        detail = getattr(getattr(e, "response", None), "text", "")
        print(f"Gagal post Bluesky: {e} {detail}".strip())
        return f"Gagal ({e})"


def post_to_threads(caption, yt_url):
    if not (THREADS_USER_ID and THREADS_ACCESS_TOKEN):
        return "Skip (Secret kosong)"
    try:
        text = f"{caption}\n\n{yt_url}"
        create_res = requests.post(
            f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads",
            data={
                "media_type": "TEXT",
                "text": text,
                "access_token": THREADS_ACCESS_TOKEN,
            },
            timeout=20,
        )
        create_res.raise_for_status()
        creation_id = create_res.json()["id"]

        time.sleep(3)
        pub_res = requests.post(
            f"https://graph.threads.net/v1.0/{THREADS_USER_ID}/threads_publish",
            data={
                "creation_id": creation_id,
                "access_token": THREADS_ACCESS_TOKEN,
            },
            timeout=20,
        )
        pub_res.raise_for_status()
        return "Berhasil"
    except Exception as e:
        detail = getattr(getattr(e, "response", None), "text", "")
        print(f"Gagal post Threads: {e} {detail}".strip())
        return f"Gagal ({e})"


def post_to_fb_page(video_file, caption, yt_url):
    if not (FB_PAGE_ID and FB_ACCESS_TOKEN):
        return "Skip (Secret kosong)"
    try:
        desc = f"{caption}\n\nTonton juga di YouTube: {yt_url}\n#mlbb #mobilelegends #mlbbindonesia"
        with open(video_file, "rb") as vf:
            res = requests.post(
                f"https://graph-video.facebook.com/{FB_GRAPH_VERSION}/{FB_PAGE_ID}/videos",
                data={
                    "description": desc,
                    "access_token": FB_ACCESS_TOKEN,
                },
                files={"source": vf},
                timeout=120,
            )
        res.raise_for_status()
        return "Berhasil (Video Native)"
    except Exception as e:
        detail = getattr(getattr(e, "response", None), "text", "")
        print(f"Gagal post FB Page: {e} {detail}".strip())
        return f"Gagal ({e})"


def cross_post_socials(video_file, copy, video_id):
    print("[7/8] Melakukan cross-post paralel ke Bluesky, Threads, dan FB Page...")
    yt_url = f"https://youtube.com/shorts/{video_id}"
    caption = f"{copy['vo_intro']}\n\n{copy['comment_bait']}"

    tasks = {
        "Bluesky": (post_to_bluesky, (caption, yt_url)),
        "Threads": (post_to_threads, (caption, yt_url)),
        "FB Page": (post_to_fb_page, (video_file, caption, yt_url)),
    }

    results = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            name: executor.submit(fn, *args)
            for name, (fn, args) in tasks.items()
        }
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except Exception as e:
                results[name] = f"Gagal ({e})"

    return results


# 8. NOTIFIKASI TELEGRAM (TANPA TOMBOL APPROVE AGAR TIDAK DOUBLE-POST)
def notify_telegram(video_id, copy, moments, publish_time_utc, social_status, actual_privacy="public"):
    print("[8/8] Mengirim laporan ke Telegram...")
    wib_time = (
        datetime.datetime.strptime(publish_time_utc, "%Y-%m-%dT%H:%M:%SZ")
        + datetime.timedelta(hours=7)
    ).strftime("%H:%M WIB")

    header = (
        "🎬 MLBB Short Baru Terpublish!"
        if actual_privacy == "public"
        else f"🎬 MLBB Short Terunggah (Status YT: {actual_privacy})"
    )
    total_dur = sum(m["duration"] for m in moments)
    momen_str = " -> ".join([f"{m['label']} ({m['duration']}s)" for m in moments])
    msg = (
        f"{header}\n\n"
        f"📌 Judul: {copy['yt_title']}\n"
        f"⏱ Total Durasi: {total_dur} detik\n"
        f"🔥 Momen: {momen_str}\n"
        f"🎙 VO Gadis: {copy['vo_intro']}\n"
        f"🌐 Status YT: {actual_privacy} ({wib_time})\n\n"
        f"📣 Cross-Post Status:\n"
        f"• Bluesky: {social_status['Bluesky']}\n"
        f"• Threads: {social_status['Threads']}\n"
        f"• FB Page: {social_status['FB Page']}\n\n"
        f"🔗 Link YT: https://youtu.be/{video_id}\n"
        f"🛠 Edit/Hapus: https://studio.youtube.com/video/{video_id}/edit"
    )
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": msg,
    }
    res = requests.post(
        f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
        json=payload,
        timeout=15,
    )
    print(f"Telegram status: {res.status_code} | Response: {res.text}")
    res.raise_for_status()


def main():
    apply_random_delay()
    history = load_json(HISTORY_FILE)
    source = pick_source_video(history)
    video_path = download_video(source["id"], video_title=source["title"])
    moments = detect_moments(video_path, cycle=history.get("cycle", 1))
    copy = generate_copywriting(source["title"], moments, history)
    vo_path = asyncio.run(create_voiceover(copy["vo_intro"]))
    final_video = render_compilation(video_path, moments, copy, vo_path)
    yt_id, publish_utc, actual_privacy = upload_and_comment(final_video, copy)

    if actual_privacy == "public":
        social_status = cross_post_socials(final_video, copy, yt_id)
    else:
        skip_msg = f"Skip (status YT: {actual_privacy})"
        print(f"WARNING: Cross-post dilewati karena status video YouTube '{actual_privacy}', bukan 'public'.")
        social_status = {
            "Bluesky": skip_msg,
            "Threads": skip_msg,
            "FB Page": skip_msg,
        }

    # Simpan history.json sebelum kirim laporan Telegram agar kegagalan notif tidak memicu upload ulang
    history["processed_ids"].append(source["id"])
    history["recent_hooks"] = (history.get("recent_hooks", []) + [copy["hook_top"]])[-10:]
    history["recent_comments"] = (history.get("recent_comments", []) + [copy["first_comment"]])[-10:]
    save_json(HISTORY_FILE, history)

    try:
        notify_telegram(yt_id, copy, moments, publish_utc, social_status, actual_privacy)
    except Exception as e:
        print(f"WARNING: Upload & history selesai, tetapi laporan Telegram gagal: {e}")

    print("Selesai sepenuhnya!")


if __name__ == "__main__":
    main()
