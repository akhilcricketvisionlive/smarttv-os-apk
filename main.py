import os
import time
import threading
import subprocess
import urllib.request

def start_server():
    try:
        from smarttv_os import app
        app.run(host='0.0.0.0', port=5000, threaded=True, use_reloader=False)
    except Exception:
        subprocess.Popen(["python3", "smarttv_os.py"])

threading.Thread(target=start_server, daemon=True).start()

for _ in range(30):
    try:
        urllib.request.urlopen("http://127.0.0.1:5000", timeout=1)
        break
    except Exception:
        time.sleep(0.5)
