import html
import os
import threading
import traceback
import socket
import subprocess

error_msg = None
server_started = False
debug_log = []
saved_native_lib_dir = ""

def log(msg):
    debug_log.append(str(msg))
    if len(debug_log) > 100:
        debug_log.pop(0)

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

    class PatchedPopen(orig_popen):
        def __init__(self, cmd, *args, **kwargs):
            if isinstance(cmd, list) and len(cmd) > 0:
                if cmd[0] == "ffmpeg":
                    cmd = [ffmpeg_path] + cmd[1:]
                    log(f"POPEN ffmpeg -> exists={os.path.exists(ffmpeg_path)} cmd={cmd[:6]}")
            try:
                super().__init__(cmd, *args, **kwargs)
            except Exception as e:
                log(f"POPEN ERROR: {e}")
                raise

    def patched_run(cmd, *args, **kwargs):
        if isinstance(cmd, list) and len(cmd) > 0:
            if cmd[0] in ("pulseaudio", "termux-wake-lock"):
                log(f"SKIPPED: {cmd[0]}")
                return None
            if cmd[0] == "ffmpeg":
                cmd = [ffmpeg_path] + cmd[1:]
                log(f"RUN ffmpeg -> exists={os.path.exists(ffmpeg_path)}")
        try:
            return orig_run(cmd, *args, **kwargs)
        except Exception as e:
            log(f"RUN ERROR: {e}")
            return None

    subprocess.Popen = PatchedPopen
    subprocess.run = patched_run

def register_debug_route(app):
    @app.route('/debug')
    def debug_info():
        ffmpeg_path = os.path.join(saved_native_lib_dir, "libffmpeg.so")
        ffmpeg_exists = os.path.exists(ffmpeg_path)
        ffmpeg_test = ""
        if ffmpeg_exists:
            try:
                out = subprocess.check_output([ffmpeg_path, "-version"], stderr=subprocess.STDOUT, text=True, timeout=5)
                ffmpeg_test = out.splitlines()[0]
            except Exception as e:
                ffmpeg_test = f"EXEC FAILED: {e}"
        else:
            ffmpeg_test = "FILE NOT FOUND"

        lines = [
            "=== SMART TV OS DEBUG ===",
            f"Local IP: {get_local_ip()}",
            f"native_lib_dir: {saved_native_lib_dir}",
            f"libffmpeg.so exists: {ffmpeg_exists}",
            f"libffmpeg.so test: {ffmpeg_test}",
            f"Files in native_lib_dir: {os.listdir(saved_native_lib_dir) if os.path.isdir(saved_native_lib_dir) else 'DIR MISSING'}",
            "",
            "=== RECENT LOGS ===",
            *debug_log
        ]
        return "<pre style='font-size:12px;padding:12px;white-space:pre-wrap;word-break:break-all;'>" + html.escape("\n".join(lines)) + "</pre>"

def start_server(native_lib_dir=""):
    global error_msg, server_started, saved_native_lib_dir
    saved_native_lib_dir = native_lib_dir
    try:
        patch_subprocess(native_lib_dir)
        local_ip = get_local_ip()
        os.environ["SMARTTV_LOCAL_IP"] = local_ip
        log(f"Starting server on IP={local_ip}")
        import smarttv_os
        if hasattr(smarttv_os, "REMOTE_HTML") and local_ip != "127.0.0.1":
            smarttv_os.REMOTE_HTML = smarttv_os.REMOTE_HTML.replace(
                "window.location.origin + '/aux_stream.ts'",
                f"'http://{local_ip}:5000/aux_stream.ts'"
            )
        if hasattr(smarttv_os, "app"):
            register_debug_route(smarttv_os.app)
            server_started = True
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
