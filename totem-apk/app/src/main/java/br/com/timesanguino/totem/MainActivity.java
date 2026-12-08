package br.com.timesanguino.totem;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.view.Gravity;
import android.widget.Button;
import android.widget.FrameLayout;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/** Totem em tela cheia: abre o painel do estúdio e não deixa sair dele. */
public class MainActivity extends Activity {
    private static final String URL = "https://lara-time-sanguino.onrender.com/totem";
    private WebView web;
    private final Handler h = new Handler(Looper.getMainLooper());

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0d0d0d"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                // links externos não saem do totem
                return !r.getUrl().toString().startsWith("https://lara-time-sanguino.onrender.com");
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) {
                    v.loadData("<body style='background:#0d0d0d;color:#fff;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;font-size:28px'>Sem internet. Tentando de novo…</body>", "text/html; charset=utf-8", "utf-8");
                    h.postDelayed(() -> web.loadUrl(URL), 15000);
                }
            }
        });
        FrameLayout layout = new FrameLayout(this);
        layout.addView(web);
        Button falar = new Button(this);
        falar.setText("🎤 Falar com a Lara");
        falar.setTextSize(20);
        falar.setOnClickListener(v -> startActivity(new Intent(this, VoiceActivity.class)));
        FrameLayout.LayoutParams pos = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.RIGHT);
        pos.setMargins(24, 24, 24, 24);
        layout.addView(falar, pos);
        setContentView(layout);
        telaCheia();
        web.loadUrl(URL);
        // recarrega a cada 30 min para pegar atualizações
        h.postDelayed(new Runnable() { public void run() { web.loadUrl(URL); h.postDelayed(this, 30 * 60 * 1000); } }, 30 * 60 * 1000);
    }

    private void telaCheia() {
        web.setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    @Override public void onWindowFocusChanged(boolean f) { super.onWindowFocusChanged(f); if (f) telaCheia(); }

    @Override public void onBackPressed() { web.loadUrl(URL); } // botão voltar só volta ao início
}
