import html
import logging
logging.getLogger("werkzeug").setLevel(logging.ERROR)
import os
import sys
import io
import time
import json
import glob
import socket
import shutil
import datetime
import subprocess
import threading
import urllib.parse
import xml.etree.ElementTree as ET
import requests
from PIL import Image, ImageDraw, ImageFont, features
from flask import Flask, request, jsonify, Response, render_template_string
import yt_dlp

app = Flask(__name__)

# ==========================================
# CONFIGURATION & PATHS
# ==========================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_FOLDER = os.path.join(BASE_DIR, "smarttv_temp")
LOCAL_MEDIA_DIR = "/sdcard/AnyCast_Video"
FULL_BACKUP_DIR = "/sdcard/SmartTV_Full_Backup"
CONFIG_FILE = os.path.join(BASE_DIR, "smarttv_node_config.json")
MALAYALAM_FONT_PATH = os.path.join(BASE_DIR, "NotoSansMalayalam.ttf")

os.makedirs(TEMP_FOLDER, exist_ok=True)
os.makedirs(LOCAL_MEDIA_DIR, exist_ok=True)

WIDTH, HEIGHT, FPS = 640, 360, 25
FRAME_BYTES = WIDTH * HEIGHT * 3
AUDIO_SAMPLE_RATE = 44100
AUDIO_CHANNELS = 2
AUDIO_CHUNK_BYTES = (AUDIO_SAMPLE_RATE // FPS) * AUDIO_CHANNELS * 2  # 7056 bytes
SILENT_AUDIO_CHUNK = b'\x00' * AUDIO_CHUNK_BYTES
PORT = 5000

def load_role():
    if len(sys.argv) > 1 and sys.argv[1].upper() in ["PRIMARY", "BACKUP"]:
        r = sys.argv[1].upper()
        with open(CONFIG_FILE, "w") as f:
            json.dump({"role": r}, f)
        return r
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                return json.load(f).get("role", "PRIMARY")
        except Exception:
            pass
    return "PRIMARY"

DEVICE_ROLE = load_role()

APPS = [
    {"id": "YOUTUBE", "name": "YouTube", "color": (210, 35, 35), "desc": "Search Videos"},
    {"id": "YTMUSIC", "name": "YT Music", "color": (230, 81, 0), "desc": "Audio & Songs"},
    {"id": "BROWSER", "name": "Web Video", "color": (2, 119, 189), "desc": "Web Stream URL"},
    {"id": "STORAGE", "name": "Storage", "color": (46, 125, 50), "desc": "Local Videos"}
]

state = {
    "role": DEVICE_ROLE,
    "active_master": DEVICE_ROLE == "PRIMARY",
    "dlna_control_url": None,
    "dlna_ip": None,
    "dlna_status": "Searching for AnyCast...",
    "screen": "HOME",
    "home_idx": 0,
    "active_app": "YOUTUBE",
    "search_text": "",
    "list_items": [],
    "list_idx": 0,
    "queue": [],
    "now_playing_title": "",
    "status_banner": "Ready",
    "aux_audio_enabled": False,
    "last_frame_ts": time.time()
}

state_lock = threading.Lock()
thumb_cache = {}
media_decoder_proc = None
media_audio_pipe = None
aux_audio_proc = None
latest_ts_clients = []
clients_lock = threading.Lock()

# ==========================================
# AUTO-BACKUP & WAKE-LOCK KEEPER
# ==========================================
def auto_backup_script():
    try:
        os.makedirs(FULL_BACKUP_DIR, exist_ok=True)
        shutil.copy2(os.path.abspath(__file__), os.path.join(FULL_BACKUP_DIR, "smarttv_os.py"))
        if os.path.exists(MALAYALAM_FONT_PATH):
            shutil.copy2(MALAYALAM_FONT_PATH, os.path.join(FULL_BACKUP_DIR, "NotoSansMalayalam.ttf"))
        rem_html = "/sdcard/Download/SmartTV_Remote.html"
        if os.path.exists(rem_html):
            shutil.copy2(rem_html, os.path.join(FULL_BACKUP_DIR, "SmartTV_Remote.html"))
        guide_txt = os.path.join(FULL_BACKUP_DIR, "HOW_TO_RESTORE_GUIDE.txt")
        if not os.path.exists(guide_txt):
            with open(guide_txt, "w", encoding="utf-8") as gf:
                gf.write("Restore Command (PRIMARY): termux-setup-storage && bash /sdcard/SmartTV_Full_Backup/restore_smarttv.sh PRIMARY\n")
                gf.write("Restore Command (BACKUP) : termux-setup-storage && bash /sdcard/SmartTV_Full_Backup/restore_smarttv.sh BACKUP\n")
    except Exception:
        pass

def keep_wakelock_alive():
    while True:
        try:
            subprocess.run(["termux-wake-lock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([
                "am", "startservice", "--user", "0",
                "-a", "com.termux.service_wake_lock",
                "com.termux/com.termux.app.TermuxService"
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        time.sleep(30)

def get_local_ip():
    target = state.get("dlna_ip") or "192.168.1.1"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target, 80))
        ip = s.getsockname()[0]
        if ip.startswith("192.168.") or ip.startswith("172.") or ip.startswith("10."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    s2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s2.connect(("8.8.8.8", 80))
        return s2.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s2.close()

# ==========================================
# DUAL-PHONE FAILOVER HEARTBEAT (UDP 5055)
# ==========================================
def failover_heartbeat_worker():
    udp_port = 5055
    if DEVICE_ROLE == "PRIMARY":
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        while True:
            try:
                msg = json.dumps({"role": "PRIMARY", "ip": get_local_ip(), "ts": time.time()}).encode("utf-8")
                sock.sendto(msg, ("255.255.255.255", udp_port))
            except Exception:
                pass
            time.sleep(3)
    else:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", udp_port))
        sock.settimeout(4)
        last_seen = 0
        while True:
            try:
                data, _ = sock.recvfrom(1024)
                info = json.loads(data.decode("utf-8"))
                if info.get("role") == "PRIMARY":
                    last_seen = time.time()
                    if state["active_master"]:
                        state["active_master"] = False
                        stop_playback()
            except socket.timeout:
                if time.time() - last_seen > 10:
                    state["active_master"] = True
            except Exception:
                time.sleep(2)

# ==========================================
# MALAYALAM + ENGLISH FONT & THUMBNAIL ENGINE
# ==========================================
HAS_RAQM = features.check("raqm")

def get_font(size, prefer_malayalam=False):
    candidates = []
    if prefer_malayalam:
        candidates.extend([
            MALAYALAM_FONT_PATH,
            "/system/fonts/NotoSansMalayalam-Regular.ttf",
            "/system/fonts/NotoSansMalayalamUI-Regular.ttf"
        ])
    candidates.extend([
        "/system/fonts/Roboto-Regular.ttf",
        "/system/fonts/DroidSans.ttf",
        "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans.ttf"
    ])
    for p in candidates:
        if os.path.exists(p):
            try:
                if HAS_RAQM:
                    return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.RAQM)
                return ImageFont.truetype(p, size)
            except Exception:
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
    return ImageFont.load_default()

FONT_LG = get_font(20, False)
FONT_MD = get_font(15, False)
FONT_SM = get_font(12, False)
FONT_ML_MD = get_font(14, True)
FONT_ML_SM = get_font(12, True)

def has_malayalam(text):
    return any('\u0D00' <= ch <= '\u0D7F' for ch in text)

def fetch_thumbnails_async(items):
    for it in items:
        key = it.get("url", "")
        if not key or key in thumb_cache:
            continue
        t_url = it.get("thumb", "")
        src = it.get("source", "")
        try:
            if t_url and t_url.startswith("http"):
                r = requests.get(t_url, timeout=4)
                if r.status_code == 200:
                    im = Image.open(io.BytesIO(r.content)).convert("RGB").resize((56, 32), Image.Resampling.LANCZOS)
                    thumb_cache[key] = im
            elif src == "LOCAL" and os.path.exists(key):
                tmp_jpg = os.path.join(TEMP_FOLDER, f"th_{abs(hash(key))}.jpg")
                subprocess.run(
                    ['ffmpeg', '-y', '-ss', '00:00:02', '-i', key, '-vframes', '1', '-s', '56x32', tmp_jpg],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                if os.path.exists(tmp_jpg):
                    im = Image.open(tmp_jpg).convert("RGB").resize((56, 32))
                    thumb_cache[key] = im
        except Exception:
            pass

def render_smarttv_ui_frame():
    img = Image.new("RGB", (WIDTH, HEIGHT), (16, 20, 28))
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, WIDTH, 44], fill=(24, 30, 42))
    now_str = datetime.datetime.now().strftime("%I:%M %p | %d %b")
    draw.text((24, 14), f"SMART TV OS ({state['role']})", fill=(77, 184, 255), font=FONT_MD)
    draw.text((WIDTH - 175, 15), now_str, fill=(220, 225, 235), font=FONT_SM)

    scr = state["screen"]

    if scr == "HOME":
        draw.text((24, 56), "Select Application (Use Web Remote D-Pad)", fill=(160, 175, 195), font=FONT_SM)
        card_w, card_h = 132, 140
        gap = 16
        start_x = 32
        y0 = 92
        for i, app_info in enumerate(APPS):
            x0 = start_x + i * (card_w + gap)
            selected = (i == state["home_idx"])
            border_col = (255, 255, 255) if selected else (45, 52, 66)
            fill_col = app_info["color"] if selected else (28, 34, 46)
            if selected:
                draw.rounded_rectangle([x0 - 4, y0 - 4, x0 + card_w + 4, y0 + card_h + 4], radius=14, outline=(77, 184, 255), width=3)
            draw.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=12, fill=fill_col, outline=border_col, width=2)
            draw.text((x0 + 12, y0 + 24), app_info["name"], fill=(255, 255, 255), font=FONT_LG)
            draw.text((x0 + 12, y0 + 66), app_info["desc"], fill=(230, 235, 240), font=FONT_SM)
            if selected:
                draw.text((x0 + 12, y0 + 106), "[Press OK]", fill=(255, 255, 180), font=FONT_SM)

    elif scr == "APP_LIST":
        app_name = state["active_app"]
        q_disp = state["search_text"][:32] or "(Use Remote)"
        hdr_font = FONT_ML_MD if has_malayalam(q_disp) else FONT_MD
        draw.text((24, 50), f"{app_name} | Search: {q_disp}", fill=(129, 212, 250), font=hdr_font)
        items = state["list_items"]
        if not items:
            draw.rounded_rectangle([24, 84, WIDTH - 24, 285], radius=10, fill=(24, 29, 39), outline=(45, 52, 66))
            draw.text((40, 170), "No items loaded. Use Web Remote Search or check Storage.", fill=(170, 180, 195), font=FONT_SM)
        else:
            idx = max(0, min(state["list_idx"], len(items) - 1))
            start_i = max(0, idx - 2)
            visible = items[start_i:start_i + 5]
            for row, it in enumerate(visible):
                real_i = start_i + row
                y = 80 + row * 42
                is_sel = (real_i == idx)
                bg = (2, 119, 189) if is_sel else (26, 32, 43)
                draw.rounded_rectangle([24, y, WIDTH - 24, y + 36], radius=8, fill=bg)

                tx, ty = 28, y + 2
                cached_th = thumb_cache.get(it.get("url", ""))
                if cached_th is not None:
                    img.paste(cached_th, (tx, ty))
                else:
                    draw.rectangle([tx, ty, tx + 56, ty + 32], fill=(40, 48, 62))
                    draw.text((tx + 14, ty + 9), "VID", fill=(160, 175, 195), font=FONT_SM)

                raw_title = it.get("title", "")
                title = f"{real_i + 1}. {raw_title[:44]}"
                t_font = FONT_ML_SM if has_malayalam(title) else FONT_SM
                draw.text((92, y + 9), title, fill=(255, 255, 255), font=t_font)

    draw.rectangle([0, HEIGHT - 40, WIDTH, HEIGHT], fill=(22, 27, 37))
    aux_txt = "3.5mm Aux: ON" if state["aux_audio_enabled"] else "3.5mm Aux: OFF"
    sb_txt = state["status_banner"][:34]
    sb_font = FONT_ML_SM if has_malayalam(sb_txt) else FONT_SM
    draw.text((24, HEIGHT - 28), f"Status: {sb_txt}", fill=(165, 214, 167), font=sb_font)
    draw.text((WIDTH - 220, HEIGHT - 28), f"{aux_txt} | Q: {len(state['queue'])}", fill=(200, 210, 220), font=FONT_SM)

    return img.tobytes()

# ==========================================
# SYNCHRONIZED SINGLE-PROCESS MEDIA DECODER
# ==========================================
def stop_playback():
    # Direct MP4 Bypass (Tubio mode) for single muxed H.264 streams
    if not a_url and ("mp4" in v_url or "googlevideo" in v_url):
        if send_dlna_live_display(v_url):
            with state_lock:
                state["status_banner"] = f"Direct: {title[:20]}"
            return

    global media_decoder_proc, media_audio_pipe, aux_audio_proc
    if media_decoder_proc and media_decoder_proc.poll() is None:
        try:
            media_decoder_proc.terminate()
        except Exception:
            pass
    media_decoder_proc = None

    if media_audio_pipe:
        try:
            media_audio_pipe.close()
        except Exception:
            pass
    media_audio_pipe = None

    if aux_audio_proc and aux_audio_proc.poll() is None:
        try:
            aux_audio_proc.terminate()
        except Exception:
            pass
    aux_audio_proc = None

    with state_lock:
        if state["screen"] == "PLAYING":
            state["screen"] = "APP_LIST" if state["list_items"] else "HOME"
        state["now_playing_title"] = ""
        state["status_banner"] = "Ready"

def resolve_playable_streams(url, source):
    if source == "LOCAL":
        if os.path.exists(url):
            return url, None
        return None, None
    try:
        ydl_opts = {
            'format': 'best[ext=mp4][vcodec^=avc1][height<=360]/best[ext=mp4][vcodec^=avc1][height<=480]/best[height<=360][acodec!=none][vcodec!=none]/best[height<=480]',
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("url"):
                return info["url"], None
            req_fmts = info.get("requested_formats") or []
            if len(req_fmts) >= 2:
                return req_fmts[0].get("url"), req_fmts[1].get("url")
    except Exception:
        pass
    if url.startswith("http"):
        return url, None
    return None, None

def read_exact(stream, size):
    buf = bytearray()
    while len(buf) < size:
        chunk = stream.read(size - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)

def start_video_on_virtual_display(item):
    stop_playback()
    title = item.get("title", "Video")
    url = item.get("url", "")
    source = item.get("source", "YOUTUBE")

    with state_lock:
        state["status_banner"] = f"Loading: {title[:22]}..."

    v_url, a_url = resolve_playable_streams(url, source)
    if not v_url:
        with state_lock:
            state["status_banner"] = "Stream load failed"
        return

    global media_decoder_proc, media_audio_pipe, aux_audio_proc
    dec_a_r, dec_a_w = os.pipe()

    if a_url:
        cmd = [
            'ffmpeg', '-re',
            '-i', v_url,
            '-i', a_url,
            '-map', '0:v:0',
            '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:flags=fast_bilinear,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS}',
            '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
            '-map', '1:a:0',
            '-ar', str(AUDIO_SAMPLE_RATE), '-ac', str(AUDIO_CHANNELS),
            '-f', 's16le', f'pipe:{dec_a_w}'
        ]
    else:
        cmd = [
            'ffmpeg', '-re',
            '-i', v_url,
            '-map', '0:v:0',
            '-vf', f'scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease:flags=fast_bilinear,pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS}',
            '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
            '-map', '0:a:0?',
            '-ar', str(AUDIO_SAMPLE_RATE), '-ac', str(AUDIO_CHANNELS),
            '-f', 's16le', f'pipe:{dec_a_w}'
        ]

    media_decoder_proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=(dec_a_w,)
    )
    os.close(dec_a_w)
    media_audio_pipe = os.fdopen(dec_a_r, 'rb')

    if state["aux_audio_enabled"]:
        try:
            subprocess.run(["pulseaudio", "--start"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            aux_audio_proc = subprocess.Popen(
                ["mpv", "--no-video", "--really-quiet", a_url or v_url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except Exception:
            pass

    with state_lock:
        state["screen"] = "PLAYING"
        state["now_playing_title"] = title
        state["status_banner"] = f"Playing: {title[:24]}"

# ==========================================
# LOCKSTEP A/V BROADCASTER WITH ANTI-FREEZE
# ==========================================
def continuous_display_broadcaster():
    a_r_fd, a_w_fd = os.pipe()

    enc_cmd = [
        'ffmpeg', '-y', '-fflags', '+genpts',
        '-f', 'rawvideo', '-vcodec', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{WIDTH}x{HEIGHT}', '-r', str(FPS), '-i', 'pipe:0',
        '-f', 's16le', '-ar', str(AUDIO_SAMPLE_RATE), '-ac', str(AUDIO_CHANNELS), '-i', f'pipe:{a_r_fd}',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency',
        '-profile:v', 'baseline', '-level', '3.0', '-pix_fmt', 'yuv420p',
        '-b:v', '450k', '-maxrate', '500k', '-bufsize', '750k', '-g', '25', '-sc_threshold', '0',
        '-c:a', 'aac', '-b:a', '96k', '-ar', str(AUDIO_SAMPLE_RATE), '-ac', str(AUDIO_CHANNELS),
        '-mpegts_flags', '+resend_headers',
        '-f', 'mpegts', 'pipe:1'
    ]
    master_enc = subprocess.Popen(
        enc_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=(a_r_fd,)
    )
    os.close(a_r_fd)
    audio_in_pipe = os.fdopen(a_w_fd, 'wb')

    def ts_reader():
        while True:
            chunk = master_enc.stdout.read(16384)
            if not chunk:
                break
            with clients_lock:
                dead = []
                for q_list in latest_ts_clients:
                    if len(q_list) < 80:
                        q_list.append(chunk)
                    else:
                        dead.append(q_list)
                for d in dead:
                    latest_ts_clients.remove(d)

    threading.Thread(target=ts_reader, daemon=True).start()

    frame_interval = 1.0 / FPS
    while True:
        t0 = time.time()
        raw_frame = None
        raw_audio = SILENT_AUDIO_CHUNK
        is_live_media = False

        if state["screen"] == "PLAYING" and media_decoder_proc is not None and media_audio_pipe is not None:
            v_data = read_exact(media_decoder_proc.stdout, FRAME_BYTES)
            if len(v_data) == FRAME_BYTES:
                raw_frame = v_data
                is_live_media = True
                a_data = read_exact(media_audio_pipe, AUDIO_CHUNK_BYTES)
                if len(a_data) == AUDIO_CHUNK_BYTES:
                    raw_audio = a_data
                elif len(a_data) > 0:
                    raw_audio = a_data + (b'\x00' * (AUDIO_CHUNK_BYTES - len(a_data)))
            else:
                stop_playback()
                with state_lock:
                    nxt = None
                    if state["queue"]:
                        nxt = state["queue"].pop(0)
                    elif state["list_items"] and (state["list_idx"] + 1) < len(state["list_items"]):
                        state["list_idx"] += 1
                        nxt = state["list_items"][state["list_idx"]]
                    if nxt:
                        threading.Thread(target=start_video_on_virtual_display, args=(nxt,), daemon=True).start()

        if raw_frame is None:
            raw_frame = render_smarttv_ui_frame()

        try:
            state["last_frame_ts"] = time.time()
            master_enc.stdin.write(raw_frame)
            master_enc.stdin.flush()
            audio_in_pipe.write(raw_audio)
            audio_in_pipe.flush()
        except Exception:
            try:
                master_enc.terminate()
                audio_in_pipe.close()
            except Exception:
                pass
            time.sleep(1)
            threading.Thread(target=continuous_display_broadcaster, daemon=True).start()
            return

        if not is_live_media:
            elapsed = time.time() - t0
            if elapsed < frame_interval:
                time.sleep(frame_interval - elapsed)

# ==========================================
# DLNA DISCOVERY & CONTINUOUS STREAM PUSH
# ==========================================
def parse_avtransport_url(location_url):
    try:
        r = requests.get(location_url, timeout=4)
        root = ET.fromstring(r.text)
        parsed = urllib.parse.urlparse(location_url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        for service in root.iter():
            if service.tag.endswith("service"):
                stype, curl = "", ""
                for child in service:
                    if child.tag.endswith("serviceType"):
                        stype = child.text or ""
                    elif child.tag.endswith("controlURL"):
                        curl = child.text or ""
                if "AVTransport" in stype and curl:
                    full_ctrl = curl if curl.startswith("http") else base + ("" if curl.startswith("/") else "/") + curl
                    return full_ctrl, parsed.hostname
    except Exception:
        pass
    return None, None

def get_dlna_transport_state():
    ctrl = state.get("dlna_control_url")
    if not ctrl:
        return "STOPPED"
    soap = '<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:GetTransportInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID></u:GetTransportInfo></s:Body></s:Envelope>'
    try:
        r = requests.post(ctrl, data=soap.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8", "SOAPACTION": '"urn:schemas-upnp-org:service:AVTransport:1#GetTransportInfo"'}, timeout=3)
        for tag in ["PLAYING", "TRANSITIONING", "PAUSED_PLAYBACK", "STOPPED", "NO_MEDIA_PRESENT"]:
            if tag in r.text:
                return tag
    except Exception:
        pass
    return "STOPPED"

def send_dlna_live_display(stream_url):
    ctrl = state.get("dlna_control_url")
    if not ctrl:
        return False
    didl = (
        f"&lt;DIDL-Lite xmlns=&quot;urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/&quot; "
        f"xmlns:dc=&quot;http://purl.org/dc/elements/1.1/&quot; "
        f"xmlns:upnp=&quot;urn:schemas-upnp-org:metadata-1-0/upnp/&quot;&gt;"
        f"&lt;item id=&quot;0&quot; parentID=&quot;-1&quot; restricted=&quot;1&quot;&gt;"
        f"&lt;dc:title&gt;Smart TV Live Display&lt;/dc:title&gt;"
        f"&lt;upnp:class&gt;object.item.videoItem&lt;/upnp:class&gt;"
        f"&lt;res protocolInfo=&quot;http-get:*:{"video/mp4" if ("mp4" in stream_url or "googlevideo" in stream_url) else "video/mp2t"}:DLNA.ORG_OP=01;DLNA.ORG_CI=0&quot;&gt;{stream_url}&lt;/res&gt;"
        f"&lt;/item&gt;&lt;/DIDL-Lite&gt;"
    )
    set_uri = f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:SetAVTransportURI xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID><CurrentURI>{html.escape(stream_url)}</CurrentURI><CurrentURIMetaData>{didl}</CurrentURIMetaData></u:SetAVTransportURI></s:Body></s:Envelope>'
    play_cmd = '<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:Play xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID><Speed>1</Speed></u:Play></s:Body></s:Envelope>'
    try:
        r1 = requests.post(ctrl, data=set_uri.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8", "SOAPACTION": '"urn:schemas-upnp-org:service:AVTransport:1#SetAVTransportURI"'}, timeout=5)
        time.sleep(0.4)
        r2 = requests.post(ctrl, data=play_cmd.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8", "SOAPACTION": '"urn:schemas-upnp-org:service:AVTransport:1#Play"'}, timeout=5)
        return r1.status_code == 200 and r2.status_code == 200
    except Exception:
        return False

def dlna_connection_keeper():
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        "MAN: \"ssdp:discover\"\r\n"
        "MX: 3\r\n"
        "ST: urn:schemas-upnp-org:service:AVTransport:1\r\n\r\n"
    ).encode("utf-8")
    while True:
        if not state["dlna_control_url"]:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                sock.settimeout(4)
                sock.sendto(msg, ("239.255.255.250", 1900))
                while True:
                    try:
                        data, _ = sock.recvfrom(4096)
                        for line in data.decode("utf-8", errors="ignore").splitlines():
                            if line.lower().startswith("location:"):
                                ctrl, host_ip = parse_avtransport_url(line.split(":", 1)[1].strip())
                                if ctrl:
                                    state["dlna_control_url"] = ctrl
                                    state["dlna_ip"] = host_ip
                                    state["dlna_status"] = f"Connected ({host_ip})"
                                    break
                        if state["dlna_control_url"]:
                            break
                    except socket.timeout:
                        break
                sock.close()
            except Exception:
                pass

        if state["active_master"] and state["dlna_control_url"]:
            tstate = get_dlna_transport_state()
            stalled = (time.time() - state.get("last_frame_ts", time.time())) > 6
            if tstate in ["STOPPED", "NO_MEDIA_PRESENT"] or stalled:
                if stalled:
                    stop_playback()
                ip = get_local_ip()
                send_dlna_live_display(f"http://{ip}:{PORT}/live_tv.ts")
                time.sleep(6)
        time.sleep(5)

# ==========================================
# SEARCH & LOCAL FILES LOADER
# ==========================================
def load_local_storage_items():
    items = []
    for ext in ("*.mp4", "*.mkv", "*.avi", "*.mp3", "*.webm", "*.mov"):
        for p in sorted(glob.glob(os.path.join(LOCAL_MEDIA_DIR, ext))):
            items.append({"title": os.path.basename(p), "url": p, "source": "LOCAL", "thumb": ""})
    with state_lock:
        state["list_items"] = items
        state["list_idx"] = 0
        state["status_banner"] = f"Loaded {len(items)} local files"
    threading.Thread(target=fetch_thumbnails_async, args=(items,), daemon=True).start()

def perform_search(query, app_mode):
    with state_lock:
        state["search_text"] = query
        state["screen"] = "APP_LIST"
        state["status_banner"] = f"Searching {app_mode}..."

    if app_mode == "STORAGE":
        load_local_storage_items()
        return

    target = query.strip()
    if not target.startswith("http"):
        q_mod = f"{target} audio song" if app_mode == "YTMUSIC" else target
        target = f"ytsearch8:{q_mod}"

    results = []
    try:
        with yt_dlp.YoutubeDL({'extract_flat': True, 'quiet': True, 'no_warnings': True}) as ydl:
            info = ydl.extract_info(target, download=False)
            if 'entries' in info and info['entries']:
                for e in info['entries']:
                    if not e:
                        continue
                    vid_id = e.get('id')
                    vid_url = e.get('url') or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else None)
                    if vid_url and not vid_url.startswith("http"):
                        vid_url = f"https://www.youtube.com/watch?v={vid_url}"
                    thumbs = e.get('thumbnails') or []
                    t_url = e.get('thumbnail') or (thumbs[0].get('url') if thumbs else (f"https://i.ytimg.com/vi/{vid_id}/default.jpg" if vid_id else ""))
                    if vid_url:
                        results.append({
                            "title": e.get('title') or f"Video ({vid_id})",
                            "url": vid_url,
                            "source": app_mode,
                            "thumb": t_url
                        })
            else:
                results.append({
                    "title": info.get('title') or "Web Stream",
                    "url": info.get('webpage_url') or target,
                    "source": app_mode,
                    "thumb": info.get('thumbnail') or ""
                })
    except Exception:
        if query.startswith("http"):
            results.append({"title": "Direct Stream URL", "url": query, "source": app_mode, "thumb": ""})

    with state_lock:
        state["list_items"] = results
        state["list_idx"] = 0
        state["status_banner"] = f"Found {len(results)} results"
    threading.Thread(target=fetch_thumbnails_async, args=(results,), daemon=True).start()

# ==========================================
# D-PAD SMART TV WEB REMOTE UI & ROUTES
# ==========================================
REMOTE_HTML = """<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><title>Smart TV Remote</title>
<style>
body{background:#0d1015;color:#fff;font-family:sans-serif;padding:12px;margin:0;text-align:center}
.card{background:#171c24;border-radius:14px;padding:14px;margin-bottom:12px;border:1px solid #28303d}
h2{margin:0 0 8px 0;font-size:16px;color:#4db8ff}
.badge{padding:3px 9px;border-radius:12px;font-size:11px;font-weight:bold}
.ok{background:#1b5e20;color:#a5d6a7}.warn{background:#b71c1c;color:#ffcdd2}
input[type=text]{width:100%;box-sizing:border-box;padding:11px;border-radius:8px;border:1px solid #3c4452;background:#101318;color:#fff;font-size:14px;margin-bottom:8px}
button{background:#263040;color:#fff;border:1px solid #3a475e;padding:11px 15px;border-radius:10px;font-size:14px;font-weight:bold;margin:4px;cursor:pointer}
button.primary{background:#0288d1;border-color:#039be5}
button.danger{background:#b71c1c;border-color:#d32f2f}
.dpad{display:grid;grid-template-columns:repeat(3,74px);gap:8px;justify-content:center;margin:10px auto}
.dpad button{height:58px;font-size:16px;margin:0}
.dpad .okbtn{background:#0288d1;border-radius:50%}
.small{font-size:12px;color:#9ca3af;word-break:break-all}
</style></head><body>

<div class="card">
  <h2>Smart TV Virtual Display Remote ({{ role }})</h2>
  <p class="small">TV DLNA: <span id="st" class="badge warn">Searching...</span> | Node: <b id="am">-</b></p>
  <p class="small">Screen: <b id="sc">HOME</b> | Status: <b id="sb" style="color:#81d4fa;">Ready</b></p>
  <p class="small">VLC Aux Display: <b id="vurl" style="color:#a5d6a7;"></b></p>
</div>

<div class="card">
  <input type="text" id="q" placeholder="Type search or paste video/stream URL...">
  <button class="primary" onclick="doSearch()">Search / Open on TV</button>
  <button onclick="auxToggle()" id="ax">Phone 3.5mm Aux: OFF</button>
</div>

<div class="card">
  <div>
    <button onclick="nav('HOME')">HOME</button>
    <button onclick="nav('BACK')">BACK</button>
    <button class="danger" onclick="nav('STOP')">STOP</button>
  </div>
  <div class="dpad">
    <div></div><button onclick="nav('UP')">▲</button><div></div>
    <button onclick="nav('LEFT')">◀</button><button class="okbtn" onclick="nav('OK')">OK</button><button onclick="nav('RIGHT')">▶</button>
    <div></div><button onclick="nav('DOWN')">▼</button><div></div>
  </div>
  <div>
    <button onclick="nav('QUEUE')">+ Add Selected to Queue</button>
    <button onclick="nav('NEXT')">Next Video</button>
  </div>
</div>

<script>
document.getElementById('vurl').innerText = window.location.origin + '/aux_stream.ts';
async function nav(cmd){await fetch('/api/nav',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:cmd})});ref();}
async function doSearch(){let q=document.getElementById('q').value.trim();if(!q)return;await fetch('/api/search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q})});ref();}
async function auxToggle(){await fetch('/api/aux_toggle',{method:'POST'});ref();}
async function ref(){
  try{
    let d=await(await fetch('/api/status')).json();
    let s=document.getElementById('st');
    s.innerText=d.dlna_status;
    s.className=d.dlna_status.includes('Connected')?'badge ok':'badge warn';
    document.getElementById('am').innerText=d.active_master?'ACTIVE':'STANDBY';
    document.getElementById('sc').innerText=d.screen+' ('+d.active_app+')';
    document.getElementById('sb').innerText=d.status_banner;
    document.getElementById('ax').innerText='Phone 3.5mm Aux: '+(d.aux_audio_enabled?'ON':'OFF');
  }catch(e){}
}
setInterval(ref,2000);ref();
</script></body></html>"""

@app.route('/')
def index():
    return render_template_string(REMOTE_HTML, role=state["role"])

@app.route('/api/status')
def api_status():
    return jsonify({
        "dlna_status": state["dlna_status"],
        "active_master": state["active_master"],
        "screen": state["screen"],
        "active_app": state["active_app"],
        "status_banner": state["status_banner"],
        "aux_audio_enabled": state["aux_audio_enabled"]
    })

@app.route('/api/search', methods=['POST'])
def api_search():
    q = (request.get_json(silent=True) or {}).get("query", "").strip()
    if q:
        app_mode = state["active_app"] if state["screen"] == "APP_LIST" else APPS[state["home_idx"]]["id"]
        state["active_app"] = app_mode
        threading.Thread(target=perform_search, args=(q, app_mode), daemon=True).start()
    return jsonify({"ok": True})

@app.route('/api/aux_toggle', methods=['POST'])
def api_aux_toggle():
    state["aux_audio_enabled"] = not state["aux_audio_enabled"]
    if not state["aux_audio_enabled"] and aux_audio_proc:
        try:
            aux_audio_proc.terminate()
        except Exception:
            pass
    return jsonify({"ok": True})

@app.route('/api/nav', methods=['POST'])
def api_nav():
    cmd = (request.get_json(silent=True) or {}).get("cmd", "")
    with state_lock:
        scr = state["screen"]
        if cmd == "HOME":
            stop_playback()
            state["screen"] = "HOME"
        elif cmd == "STOP":
            stop_playback()
        elif cmd == "BACK":
            if scr == "PLAYING":
                stop_playback()
            elif scr == "APP_LIST":
                state["screen"] = "HOME"
        elif cmd == "LEFT" and scr == "HOME":
            state["home_idx"] = (state["home_idx"] - 1) % len(APPS)
        elif cmd == "RIGHT" and scr == "HOME":
            state["home_idx"] = (state["home_idx"] + 1) % len(APPS)
        elif cmd == "UP" and scr == "APP_LIST" and state["list_items"]:
            state["list_idx"] = (state["list_idx"] - 1) % len(state["list_items"])
        elif cmd == "DOWN" and scr == "APP_LIST" and state["list_items"]:
            state["list_idx"] = (state["list_idx"] + 1) % len(state["list_items"])
        elif cmd == "OK":
            if scr == "HOME":
                chosen = APPS[state["home_idx"]]["id"]
                state["active_app"] = chosen
                state["screen"] = "APP_LIST"
                if chosen == "STORAGE":
                    threading.Thread(target=load_local_storage_items, daemon=True).start()
            elif scr == "APP_LIST" and state["list_items"]:
                item = state["list_items"][state["list_idx"]]
                threading.Thread(target=start_video_on_virtual_display, args=(item,), daemon=True).start()
        elif cmd == "QUEUE" and scr == "APP_LIST" and state["list_items"]:
            item = state["list_items"][state["list_idx"]]
            state["queue"].append(item)
            state["status_banner"] = f"Queued: {item['title'][:25]}"
        elif cmd == "NEXT":
            stop_playback()
            nxt = None
            if state["queue"]:
                nxt = state["queue"].pop(0)
            elif state["list_items"] and (state["list_idx"] + 1) < len(state["list_items"]):
                state["list_idx"] += 1
                nxt = state["list_items"][state["list_idx"]]
            if nxt:
                threading.Thread(target=start_video_on_virtual_display, args=(nxt,), daemon=True).start()
    return jsonify({"ok": True})

def stream_live_ts_response():
    q_list = []
    with clients_lock:
        latest_ts_clients.append(q_list)
    def gen():
        try:
            while True:
                if q_list:
                    yield q_list.pop(0)
                else:
                    time.sleep(0.02)
        finally:
            with clients_lock:
                if q_list in latest_ts_clients:
                    latest_ts_clients.remove(q_list)
    resp = Response(gen(), mimetype='video/mp2t')
    resp.headers['transferMode.dlna.org'] = 'Streaming'
    resp.headers['contentFeatures.dlna.org'] = 'DLNA.ORG_OP=00;DLNA.ORG_CI=0'
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/live_tv.ts')
def live_tv_ts():
    return stream_live_ts_response()

@app.route('/aux_stream.ts')
def aux_stream_ts():
    return stream_live_ts_response()

if __name__ == '__main__':
    auto_backup_script()
    ip = get_local_ip()
    print("\n====================================================")
    print(f" Smart TV OS Node : {DEVICE_ROLE}")
    print(f" Web Remote URL   : http://{ip}:{PORT}")
    print(f" Live TV Stream   : http://{ip}:{PORT}/live_tv.ts")
    print(f" VLC Aux Stream   : http://{ip}:{PORT}/aux_stream.ts")
    print("====================================================\n")
    threading.Thread(target=keep_wakelock_alive, daemon=True).start()
    threading.Thread(target=continuous_display_broadcaster, daemon=True).start()
    threading.Thread(target=failover_heartbeat_worker, daemon=True).start()
    threading.Thread(target=dlna_connection_keeper, daemon=True).start()
    app.run(host='0.0.0.0', port=PORT, threaded=True)
