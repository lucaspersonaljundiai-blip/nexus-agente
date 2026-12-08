package br.com.timesanguino.totem;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.media.*;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.*;
import org.json.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import okhttp3.*;

public class VoiceActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final OkHttpClient client = new OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(0, TimeUnit.SECONDS).build();
    private final AtomicBoolean running = new AtomicBoolean(true);
    private final BlockingQueue<byte[]> audio = new LinkedBlockingQueue<>(150);
    private volatile long lastActivity = System.currentTimeMillis();
    private volatile boolean speaking = false;
    private volatile int playbackGeneration = 0;
    private WebSocket socket;
    private AudioRecord mic;
    private AudioTrack player;
    private AcousticEchoCanceler echo;
    private NoiseSuppressor noise;
    private AudioManager manager;
    private int oldMode;
    private TextView status, caption;
    private View circle;
    private String transcript = "";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(5894 | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL); layout.setGravity(Gravity.CENTER);
        layout.setPadding(32, 16, 32, 16); layout.setBackgroundColor(Color.rgb(13,13,13));
        circle = new View(this); layout.addView(circle, new LinearLayout.LayoutParams(110,110));
        status = new TextView(this); status.setTextColor(Color.WHITE); status.setTextSize(24); status.setGravity(Gravity.CENTER);
        layout.addView(status); caption = new TextView(this); caption.setTextColor(Color.WHITE); caption.setTextSize(22); caption.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(-1, 0, 1); layout.addView(caption, cp);
        Button end = new Button(this); end.setText("Encerrar"); end.setTextSize(22); end.setOnClickListener(v -> finish()); layout.addView(end);
        setContentView(layout); showState("Conectando…", false);
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        else connect();
    }
    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == 1 && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) connect();
        else { Toast.makeText(this, "Permissão de microfone necessária", Toast.LENGTH_LONG).show(); finish(); }
    }
    private void showState(String text, boolean talking) {
        ui.post(() -> { if (!running.get()) return; status.setText(text); GradientDrawable shape = new GradientDrawable(); shape.setShape(GradientDrawable.OVAL); shape.setColor(talking ? Color.rgb(238,120,60) : Color.rgb(60,170,130)); circle.setBackground(shape); });
    }
    private void error(String message) {
        ui.post(() -> { if (running.get()) { Toast.makeText(this, message, Toast.LENGTH_LONG).show(); finish(); } });
    }
    private void connect() {
        Request request = new Request.Builder().url("https://lara-time-sanguino.onrender.com/totem/api/gemini-token").build();
        client.newCall(request).enqueue(new Callback() {
            public void onFailure(Call call, java.io.IOException e) { error("Sem conexão"); }
            public void onResponse(Call call, Response response) {
                try (Response r = response) {
                    if (!r.isSuccessful() || r.body() == null) { error("Voz indisponível"); return; }
                    JSONObject result = new JSONObject(r.body().string());
                    if (!running.get()) return;
                    String token = result.getString("token");
                    Request ws = new Request.Builder().url("https://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained").header("Authorization", "Token " + token).build();
                    socket = client.newWebSocket(ws, new WebSocketListener() {
                        @Override public void onOpen(WebSocket s, Response ignored) {
                            try { s.send(new JSONObject().put("setup", new JSONObject().put("model", result.getString("model"))).toString()); }
                            catch (JSONException e) { error("Voz indisponível"); }
                        }
                        @Override public void onMessage(WebSocket s, String text) { handle(s, text); }
                        @Override public void onFailure(WebSocket s, Throwable t, Response response) { error("Sem conexão"); }
                        @Override public void onClosed(WebSocket s, int code, String reason) { error("Sessão encerrada"); }
                    });
                    ui.postDelayed(() -> { if (running.get()) finish(); }, 5 * 60 * 1000);
                } catch (Exception e) { error("Voz indisponível"); }
            }
        });
    }
    private void handle(WebSocket s, String text) {
        try {
            JSONObject msg = new JSONObject(text);
            if (msg.has("setupComplete")) {
                startAudio();
                s.send(new JSONObject().put("realtimeInput", new JSONObject().put("text", "Cumprimente a pessoa exatamente assim: Oi, eu sou a Lara! Que bom que você veio. Como posso te ajudar?")).toString());
                return;
            }
            JSONObject content = msg.optJSONObject("serverContent"); if (content == null) return;
            if (content.optBoolean("interrupted")) {
                playbackGeneration++; audio.clear(); if (player != null) { player.pause(); player.flush(); player.play(); }
                speaking = false; showState("Ouvindo", false); lastActivity = System.currentTimeMillis();
            }
            JSONObject input = content.optJSONObject("inputTranscription");
            if (input != null && !input.optString("text").isEmpty()) lastActivity = System.currentTimeMillis();
            JSONObject output = content.optJSONObject("outputTranscription");
            if (output != null) { transcript += output.optString("text"); String display = transcript; ui.post(() -> caption.setText(display)); lastActivity = System.currentTimeMillis(); }
            JSONObject turn = content.optJSONObject("modelTurn");
            if (turn != null) {
                JSONArray parts = turn.optJSONArray("parts");
                if (parts != null) for (int i = 0; i < parts.length(); i++) {
                    JSONObject inline = parts.optJSONObject(i).optJSONObject("inlineData");
                    if (inline != null && inline.optString("mimeType").startsWith("audio/pcm")) {
                        byte[] pcm = Base64.decode(inline.getString("data"), Base64.DEFAULT);
                        if (!audio.offer(pcm)) { error("Áudio indisponível"); return; }
                        speaking = true; lastActivity = System.currentTimeMillis(); showState("Lara falando", true);
                    }
                }
            }
            if (content.optBoolean("turnComplete")) { transcript = ""; speaking = false; lastActivity = System.currentTimeMillis(); showState("Ouvindo", false); }
        } catch (Exception e) { error("Voz indisponível"); }
    }
    private void startAudio() {
        try {
            manager = (AudioManager)getSystemService(Context.AUDIO_SERVICE); oldMode = manager.getMode(); manager.setMode(AudioManager.MODE_IN_COMMUNICATION); manager.setSpeakerphoneOn(true);
            int min = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            mic = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, 6400));
            if (mic.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException();
            if (AcousticEchoCanceler.isAvailable()) { echo = AcousticEchoCanceler.create(mic.getAudioSessionId()); if (echo != null) echo.setEnabled(true); }
            if (NoiseSuppressor.isAvailable()) { noise = NoiseSuppressor.create(mic.getAudioSessionId()); if (noise != null) noise.setEnabled(true); }
            int outMin = AudioTrack.getMinBufferSize(24000, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
            player = new AudioTrack.Builder().setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()).setAudioFormat(new AudioFormat.Builder().setSampleRate(24000).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build()).setBufferSizeInBytes(Math.max(outMin, 9600)).setTransferMode(AudioTrack.MODE_STREAM).build();
            player.play(); mic.startRecording(); showState("Ouvindo", false);
            new Thread(() -> { byte[] data = new byte[1280]; while (running.get()) { int n = mic.read(data, 0, data.length); if (n <= 0) break; try { JSONObject a = new JSONObject().put("mimeType", "audio/pcm;rate=16000").put("data", Base64.encodeToString(data, 0, n, Base64.NO_WRAP)); if (socket != null) socket.send(new JSONObject().put("realtimeInput", new JSONObject().put("audio", a)).toString()); } catch (JSONException e) { break; } } }).start();
            new Thread(() -> { while (running.get()) { try { byte[] chunk = audio.poll(1, TimeUnit.SECONDS); int generation = playbackGeneration; if (chunk != null && player != null) for (int pos = 0; pos < chunk.length && running.get() && generation == playbackGeneration;) { int n = player.write(chunk, pos, Math.min(1920, chunk.length - pos)); if (n <= 0) break; pos += n; } } catch (Exception e) { break; } } }).start();
            ui.postDelayed(new Runnable() { public void run() { if (!running.get()) return; if (!speaking && audio.isEmpty() && System.currentTimeMillis() - lastActivity >= 30000) finish(); else ui.postDelayed(this, 1000); } }, 1000);
        } catch (Exception e) { error("Áudio indisponível"); }
    }
    @Override protected void onDestroy() {
        running.set(false); if (socket != null) socket.close(1000, "fim");
        if (mic != null) { try { mic.stop(); } catch (Exception ignored) {} mic.release(); }
        if (echo != null) echo.release(); if (noise != null) noise.release();
        if (player != null) { try { player.pause(); player.flush(); } catch (Exception ignored) {} player.release(); }
        if (manager != null) { manager.setSpeakerphoneOn(false); manager.setMode(oldMode); }
        client.dispatcher().cancelAll(); super.onDestroy();
    }
}
