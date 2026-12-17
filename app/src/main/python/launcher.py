import threading
import smarttv_os

def start_server():
    try:
        if hasattr(smarttv_os, "app"):
            smarttv_os.app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)
    except Exception as e:
        print("Server error:", e)

def start_in_background():
    t = threading.Thread(target=start_server, daemon=True)
    t.start()
