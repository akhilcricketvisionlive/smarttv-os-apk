import threading
import traceback
import socket
import time

error_msg = None
server_started = False

def start_server():
    global error_msg, server_started
    try:
        import smarttv_os
        server_started = True
        if hasattr(smarttv_os, "app"):
            smarttv_os.app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
        else:
            error_msg = "Error: 'app' object not found in smarttv_os.py"
    except Exception:
        error_msg = traceback.format_exc()

def start_in_background():
    t = threading.Thread(target=start_server, daemon=True)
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
