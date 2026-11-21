package br.com.neo.android;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.text.Normalizer;
import java.util.Locale;

public class MainActivity extends Activity {
    private EditText command;
    private TextView status;
    private boolean interrupted = false;

    private static String normalize(String value) {
        return Normalizer.normalize(value.toLowerCase(Locale.ROOT), Normalizer.Form.NFD)
            .replaceAll("\\p{M}+", "").trim();
    }

    private TextView text(String value, float size, int color) {
        TextView t = new TextView(this); t.setText(value); t.setTextColor(color); t.setTextSize(size);
        t.setPadding(0, 12, 0, 14); return t;
    }
    private Button button(String label) {
        Button b = new Button(this); b.setText(label); b.setAllCaps(false); return b;
    }
    private void report(String message) { status.setText(message); }
    private void launch(Intent intent, String label) {
        try {
            startActivity(intent);
            report("Solicitação de abertura enviada: " + label + ". Verifique o aplicativo na tela. Não é uma confirmação automática.");
        } catch (Exception ex) { report("Não consegui abrir " + label + ": aplicativo indisponível."); }
    }
    private void execute(String raw) {
        interrupted = false;
        String value = normalize(raw);
        if (value.isEmpty()) { report("Digite um comando."); return; }
        if (value.contains("calculadora")) {
            launch(Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, Intent.CATEGORY_APP_CALCULATOR), "Calculadora");
        } else if (value.contains("configurac") || value.contains("ajustes")) {
            launch(new Intent(Settings.ACTION_SETTINGS), "Configurações");
        } else if (value.contains("navegador") || value.contains("site")) {
            launch(new Intent(Intent.ACTION_VIEW, Uri.parse("https://example.org")), "Navegador");
        } else if (value.startsWith("tocar em ") || value.startsWith("clique em ")) {
            String wanted = raw.replaceFirst("(?i)^\\s*(tocar em|clique em)\\s+", "").trim();
            NeoAccessibilityService svc = NeoAccessibilityService.instance();
            if (svc == null) {
                report("Controle de acessibilidade desativado. Ative-o nas configurações do Android somente se desejar tocar em elementos por comando.");
            } else if (wanted.length() < 2 || wanted.length() > 80) {
                report("Nome do elemento inválido.");
            } else {
                boolean ok = svc.clickVisibleText(wanted);
                report(ok ? "Toque solicitado e aceito pelo Android em: "+wanted : "Elemento clicável não encontrado: "+wanted);
            }
        } else {
            report("Comando não reconhecido. Exemplos: 'abrir calculadora', 'abrir configurações', 'abrir navegador'.\nA interpretação por Liquid LFM2.5 ainda não está integrada nesta versão.");
        }
    }

    @Override public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(28, 32, 28, 28);
        body.setBackgroundColor(Color.rgb(12, 18, 30));
        ScrollView scroll = new ScrollView(this);
        scroll.addView(body);
        setContentView(scroll);
        TextView title = text("NEO Android", 28, Color.WHITE);
        title.setTypeface(null, Typeface.BOLD); body.addView(title);
        body.addView(text("Protótipo local • sem nuvem • sem telemetria", 13, 0xff9cc8ff));
        body.addView(text("Teste comandos simples. Nada é executado sem você tocar em Executar.", 16, Color.WHITE));
        command = new EditText(this);
        command.setSingleLine(false);
        command.setTextColor(Color.WHITE);
        command.setHintTextColor(0xff9cabbf);
        command.setHint("Ex.: abrir calculadora");
        command.setBackgroundTintList(android.content.res.ColorStateList.valueOf(0xff9cc8ff));
        body.addView(command);
        Button execute = button("Executar comando"); body.addView(execute);
        execute.setOnClickListener(v -> execute(command.getText().toString()));
        Button stop = button("Parar / limpar comando"); body.addView(stop);
        stop.setOnClickListener(v -> {
            interrupted = true;
            command.setText("");
            report("Parado. Nenhum comando pendente.");
        });
        Button access = button("Configurar acessibilidade (opcional)"); body.addView(access);
        access.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        status = text("Pronto para comandos. Motor Liquid ainda não integrado.", 15, 0xffbfe6ff);
        body.addView(status);
        body.addView(text("Aviso: ações iniciadas em outros aplicativos não são revertidas pelo botão Parar. A acessibilidade requer habilitação manual no Android.", 12, 0xffb5bdc8));
    }
}
