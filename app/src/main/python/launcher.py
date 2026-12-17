import os
import threading
import traceback
import socket
import subprocess

error_msg = None
server_started = False

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def patch_subprocess(native_lib_dir):
    ffmpeg_path = os.path.join(native_lib_dir, "libffmpeg.so") if native_lib_dir else "ffmpeg"
    orig_popen = subprocess.Popen
    orig_run = subprocess.run

    def patched_popen(cmd, *args, **kwargs):
        if isinstance(cmd, list) and len(cmd) > 0:
            if cmd[0] in ("pulseaudio", "termux-wake-lock"):
                return None
            if cmd[0] == "ffmpeg" and os.path.exists(ffmpeg_path):
                cmd = [ffmpeg_path] + cmd[1:]
        return orig_popen(cmd, *args, **kwargs)

    def patched_run(cmd, *args, **kwargs):
        if isinstance(cmd, list) and len(cmd) > 0:
            if cmd[0] in ("pulseaudio", "termux-wake-lock"):
                return None
            if cmd[0] == "ffmpeg" and os.path.exists(ffmpeg_path):
                cmd = [ffmpeg_path] + cmd[1:]
        return orig_run(cmd, *args, **kwargs)

    subprocess.Popen = patched_popen
    subprocess.run = patched_run

def start_server(native_lib_dir=""):
    global error_msg, server_started
    try:
        patch_subprocess(native_lib_dir)
        local_ip = get_local_ip()
        os.environ["SMARTTV_LOCAL_IP"] = local_ip
        import smarttv_os
        if hasattr(smarttv_os, "REMOTE_HTML") and local_ip != "127.0.0.1":
            smarttv_os.REMOTE_HTML = smarttv_os.REMOTE_HTML.replace(
                "window.location.origin + '/aux_stream.ts'",
                f"'http://{local_ip}:5000/aux_stream.ts'"
            )
        server_started = True
        if hasattr(smarttv_os, "app"):
            smarttv_os.app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=False)
        else:
            error_msg = "Error: 'app' object not found in smarttv_os.py"
    except Exception:
        error_msg = traceback.format_exc()

def start_in_background(native_lib_dir=""):
    t = threading.Thread(target=start_server, args=(native_lib_dir,), daemon=True)
    t.start()

def get_status():
    if error_msg:
        return "ERROR:" + error_msg
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", 5000))
        s.close()
        return "READY"
    except Exception:
        return "WAITING"
