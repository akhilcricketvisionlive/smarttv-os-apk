import threading
import traceback

error_msg = None

def start_server():
    global error_msg
    try:
        import smarttv_os
        if hasattr(smarttv_os, "app"):
            smarttv_os.app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
    except Exception:
        error_msg = traceback.format_exc()

def start_in_background():
    t = threading.Thread(target=start_server, daemon=True)
    t.start()

def get_error():
    return error_msg if error_msg else ""
