#!/data/data/com.termux/files/usr/bin/bash
pkill -f smarttv_os.py
cd ~/smarttv_apk/app/src/main/python
nohup python3 smarttv_os.py >/dev/null 2>&1 &
sleep 2
termux-open-url "http://127.0.0.1:5000"
