[app]
title = Smart TV OS
package.name = smarttvos
package.domain = org.anproaudio
source.dir = .
source.include_exts = py,png,jpg,html,css,js,json
version = 1.0
requirements = python3,flask,werkzeug,jinja2,markupsafe,itsdangerous,click,blinker,requests,urllib3,certifi,charset-normalizer,idna,yt-dlp
orientation = portrait
fullscreen = 0
android.permissions = INTERNET,ACCESS_NETWORK_STATE,ACCESS_WIFI_STATE,CHANGE_WIFI_MULTICAST_STATE,WAKE_LOCK,FOREGROUND_SERVICE
android.api = 33
android.minapi = 24
android.ndk = 25b
android.accept_sdk_license = True
android.archs = arm64-v8a
android.allow_backup = True
p4a.bootstrap = webview
p4a.port = 5000

[buildozer]
log_level = 2
warn_on_root = 1
