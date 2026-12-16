import time
import threading
import urllib.request
from smarttv_os import app

def run_flask():
    app.run(host='0.0.0.0', port=5000, threaded=True, use_reloader=False)

threading.Thread(target=run_flask, daemon=True).start()

for _ in range(40):
    try:
        urllib.request.urlopen("http://127.0.0.1:5000", timeout=1)
        break
    except Exception:
        time.sleep(0.5)

while True:
    time.sleep(60)
