package org.anproaudio.smarttvos;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import androidx.appcompat.app.AppCompatActivity;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends AppCompatActivity {
    private WebView webView;
    private Handler handler = new Handler(Looper.getMainLooper());
    private int attempts = 0;
    private WifiManager.MulticastLock multicastLock;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        try {
            WifiManager wifi = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wifi != null) {
                multicastLock = wifi.createMulticastLock("smarttv_multicast_lock");
                multicastLock.setReferenceCounted(true);
                multicastLock.acquire();
            }
        } catch (Exception ignored) {}

        webView = new WebView(this);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        webView.setWebViewClient(new WebViewClient());
        setContentView(webView);

        webView.loadData("<h2 style='font-family:sans-serif;text-align:center;margin-top:40%;color:#333;'>Starting Smart TV OS...</h2>", "text/html", "UTF-8");

        try {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }
            String nativeLibDir = getApplicationInfo().nativeLibraryDir;
            Python.getInstance().getModule("launcher").callAttr("start_in_background", nativeLibDir);
            checkServer();
        } catch (Exception e) {
            webView.loadData("<pre style='color:red;padding:16px;'>" + e.toString() + "</pre>", "text/html", "UTF-8");
        }
    }

    private void checkServer() {
        handler.postDelayed(() -> {
            try {
                String status = Python.getInstance().getModule("launcher").callAttr("get_status").toString();
                if (status.equals("READY")) {
                    webView.loadUrl("http://127.0.0.1:5000");
                } else if (status.startsWith("ERROR:")) {
                    String err = status.substring(6).replace("<", "&lt;");
                    webView.loadData("<pre style='color:red;padding:16px;font-size:12px;'>" + err + "</pre>", "text/html", "UTF-8");
                } else if (attempts < 30) {
                    attempts++;
                    checkServer();
                } else {
                    webView.loadData("<h3 style='color:red;padding:16px;'>Server timeout on port 5000.</h3>", "text/html", "UTF-8");
                }
            } catch (Exception e) {
                webView.loadData("<pre style='color:red;padding:16px;'>" + e.toString() + "</pre>", "text/html", "UTF-8");
            }
        }, 1000);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (multicastLock != null && multicastLock.isHeld()) {
            multicastLock.release();
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
