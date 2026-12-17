package org.anproaudio.smarttvos;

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

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        webView = new WebView(this);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        webView.setWebViewClient(new WebViewClient());
        setContentView(webView);

        try {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }
            Python.getInstance().getModule("launcher").callAttr("start_in_background");

            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                try {
                    String err = Python.getInstance().getModule("launcher").callAttr("get_error").toString();
                    if (!err.isEmpty()) {
                        webView.loadData("<pre style='color:red;padding:16px;'>" + err.replace("<", "&lt;") + "</pre>", "text/html", "UTF-8");
                    } else {
                        webView.loadUrl("http://127.0.0.1:5000");
                    }
                } catch (Exception e) {
                    webView.loadData("<pre style='color:red;padding:16px;'>" + e.toString() + "</pre>", "text/html", "UTF-8");
                }
            }, 2500);
        } catch (Exception e) {
            webView.loadData("<pre style='color:red;padding:16px;'>" + e.toString() + "</pre>", "text/html", "UTF-8");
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
