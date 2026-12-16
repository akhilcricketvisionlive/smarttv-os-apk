import os
import sys
import threading
import subprocess
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.clock import Clock
from kivy.utils import platform

if platform == 'android':
    from android.permissions import request_permissions, Permission
    from jnius import autoclass

class SmartTVApp(App):
    def build(self):
        self.server_started = False
        layout = BoxLayout(orientation='vertical', padding=25, spacing=18)
        self.title_lbl = Label(text="SMART TV OS SERVER", font_size='24sp', bold=True, size_hint=(1, 0.2))
        self.status_lbl = Label(text="Select Node Role to Start Server", font_size='16sp', size_hint=(1, 0.25))
        
        btn_primary = Button(text="START AS PRIMARY", background_color=(0.01, 0.53, 0.82, 1), font_size='18sp', bold=True, size_hint=(1, 0.2))
        btn_primary.bind(on_press=lambda x: self.start_node("PRIMARY"))
        
        btn_backup = Button(text="START AS BACKUP", background_color=(0.18, 0.49, 0.20, 1), font_size='18sp', bold=True, size_hint=(1, 0.2))
        btn_backup.bind(on_press=lambda x: self.start_node("BACKUP"))
        
        layout.add_widget(self.title_lbl)
        layout.add_widget(self.status_lbl)
        layout.add_widget(btn_primary)
        layout.add_widget(btn_backup)
        
        if platform == 'android':
            request_permissions([
                Permission.INTERNET,
                Permission.ACCESS_NETWORK_STATE,
                Permission.ACCESS_WIFI_STATE,
                Permission.CHANGE_WIFI_MULTICAST_STATE,
                Permission.WAKE_LOCK,
                Permission.READ_EXTERNAL_STORAGE,
                Permission.WRITE_EXTERNAL_STORAGE
            ])
        return layout

    def acquire_locks(self):
        if platform == 'android':
            try:
                PythonActivity = autoclass('org.kivy.android.PythonActivity')
                Context = autoclass('android.content.Context')
                activity = PythonActivity.mActivity
                pm = activity.getSystemService(Context.POWER_SERVICE)
                self.wl = pm.newWakeLock(1, "SmartTVOS:WakeLock")
                self.wl.acquire()
                wm = activity.getSystemService(Context.WIFI_SERVICE)
                self.ml = wm.createMulticastLock("SmartTVOS:Multicast")
                self.ml.acquire()
            except Exception as e:
                print("Lock error:", e)

    def start_node(self, role):
        if self.server_started:
            self.status_lbl.text = f"Already Running ({role})\nOpen Browser: http://127.0.0.1:5000"
            return
        self.server_started = True
        self.acquire_locks()
        sys.argv = ["smarttv_os.py", role]
        threading.Thread(target=self.run_backend, args=(role,), daemon=True).start()
        self.status_lbl.text = f"RUNNING ({role})\nWeb Remote: http://127.0.0.1:5000\nKeep app minimized."

    def run_backend(self, role):
        import smarttv_os
        smarttv_os.DEVICE_ROLE = role
        smarttv_os.state["role"] = role
        smarttv_os.state["active_master"] = (role == "PRIMARY")
        smarttv_os.auto_backup_script()
        threading.Thread(target=smarttv_os.continuous_display_broadcaster, daemon=True).start()
        threading.Thread(target=smarttv_os.failover_heartbeat_worker, daemon=True).start()
        threading.Thread(target=smarttv_os.dlna_connection_keeper, daemon=True).start()
        smarttv_os.app.run(host='0.0.0.0', port=5000, threaded=True)

if __name__ == '__main__':
    SmartTVApp().run()
