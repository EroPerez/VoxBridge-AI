package com.voxbridge.mobile;

import android.Manifest;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.LinearGradient;
import android.graphics.Shader;
import android.text.Editable;
import android.text.TextWatcher;
import android.net.http.SslError;
import android.webkit.HttpAuthHandler;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.ScrollView;
import java.net.URI;

/** Android host for the real VoxBridge WebRTC client; no JavaScript native bridge. */
public final class MainActivity extends Activity {
    private static final int MIC_REQUEST = 41;
    private WebView web;
    private PermissionRequest pending;
    private URI origin;
    private boolean settingsOpen;
    private NsdManager.DiscoveryListener discovery;
    private Button searchButton;

    private void stopSearch() {
        if (discovery == null) return;
        try {
            getSystemService(NsdManager.class).stopServiceDiscovery(discovery);
        } catch (IllegalArgumentException | SecurityException ignored) {}
        discovery = null;
        searchButton.setEnabled(true);
        searchButton.setText("Buscar PC en la red");
    }

    private void search(EditText host, Button button) {
        stopSearch();
        searchButton = button;
        NsdManager manager = getSystemService(NsdManager.class);
        if (manager == null) return;
        button.setText("Buscando…");
        button.setEnabled(false);
        NsdManager.DiscoveryListener listener = new NsdManager.DiscoveryListener() {
            @Override public void onDiscoveryStarted(String type) {}
            @Override public void onDiscoveryStopped(String type) {}
            @Override public void onServiceLost(NsdServiceInfo info) {}
            @Override public void onStartDiscoveryFailed(String type, int error) {
                runOnUiThread(() -> { if (discovery == this) stopSearch(); });
            }
            @Override public void onStopDiscoveryFailed(String type, int error) {}
            @Override public void onServiceFound(NsdServiceInfo info) {
                NsdManager.DiscoveryListener owner = this;
                runOnUiThread(() -> {
                    if (discovery != owner) return;
                    manager.resolveService(info, new NsdManager.ResolveListener() {
                        @Override public void onResolveFailed(NsdServiceInfo service, int code) {}
                        @Override public void onServiceResolved(NsdServiceInfo service) {
                            runOnUiThread(() -> {
                                java.net.InetAddress ip = service.getHost();
                                if (discovery != owner || !(ip instanceof java.net.Inet4Address)
                                        || !ip.isSiteLocalAddress() || service.getPort() < 1) return;
                                stopSearch();
                                host.setText("https://" + ip.getHostAddress() + ":" + service.getPort());
                                button.setText("Comprueba la dirección con tu PC");
                            });
                        }
                    });
                });
            }
        };
        discovery = listener;
        try {
            manager.discoverServices("_voxbridge._tcp.", NsdManager.PROTOCOL_DNS_SD, listener);
        } catch (SecurityException | IllegalArgumentException error) { stopSearch(); }
        button.postDelayed(() -> {
            if (discovery == listener) {
                stopSearch();
                button.setText("Sin resultados · Reintentar");
            }
        }, 8000);
    }
    private static final String SERVER = "serverOrigin";

    private String savedServer() {
        return getPreferences(MODE_PRIVATE).getString(SERVER, "");
    }

    private URI validate(String text) throws java.net.URISyntaxException {
        URI uri = new URI(text.trim());
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null ||
                uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null ||
                uri.getPort() == 0 || uri.getPort() > 65535 ||
                (!uri.getRawPath().isEmpty() && !"/".equals(uri.getRawPath()) && !"/mobile/".equals(uri.getRawPath()))) {
            throw new IllegalArgumentException();
        }
        return new URI("https", null, uri.getHost(), uri.getPort(), null, null, null);
    }

    private String destination = "/mobile/";

    private void launch(String path) {
        destination = path;
        try {
            origin = validate(savedServer());
        } catch (IllegalArgumentException | java.net.URISyntaxException ex) {
            showScreen(true, true);
            return;
        }
        openClient();
    }

    private void option(LinearLayout parent, String title, String detail, int icon, Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(16), dp(15), dp(16), dp(15));
        row.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x33ffffff),
                rounded(0xff102440, 0xff345477, 16), null));
        android.widget.ImageView mark = new android.widget.ImageView(this);
        mark.setImageResource(icon);
        mark.setColorFilter(0xff31c4fa);
        row.addView(mark, dp(24), dp(24));
        LinearLayout copy = new LinearLayout(this);
        copy.setOrientation(LinearLayout.VERTICAL);
        copy.setPadding(dp(14), 0, dp(8), 0);
        TextView heading = label(title, 17, Color.WHITE, true);
        TextView subtitle = label(detail, 14, 0xffb9c9de, false);
        heading.setGravity(Gravity.START);
        subtitle.setGravity(Gravity.START);
        add(copy, heading, 0);
        add(copy, subtitle, 4);
        row.addView(copy, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        row.addView(label("›", 24, 0xff31c4fa, false));
        row.setContentDescription(title + ". " + detail);
        row.setFocusable(true);
        row.setOnClickListener(v -> action.run());
        add(parent, row, 12);
    }
    private boolean runtimePermission;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        showLauncher();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private GradientDrawable rounded(int fill, int edge, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(fill); shape.setCornerRadius(dp(radius)); shape.setStroke(dp(1), edge);
        return shape;
    }
    private TextView label(String text, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        view.setGravity(Gravity.CENTER);
        return view;
    }

    private void add(LinearLayout parent, View child, int gap) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(gap);
        parent.addView(child, params);
    }

    private View soundMark() {
        return new View(this) {
            private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            private final int[] bars = {18, 32, 48, 32, 18};

            @Override protected void onDraw(Canvas canvas) {
                float cx = getWidth() / 2f, cy = getHeight() / 2f;
                paint.setStrokeCap(Paint.Cap.ROUND);
                paint.setStrokeWidth(dp(2));
                paint.setShader(null);
                for (int i = 0; i < 16; i++) {
                    float x = dp(45) + i * (cx - dp(50)) / 15;
                    float h = dp(2) + dp(14) * (1 - i / 16f) * (float)Math.abs(Math.sin(i * 0.64));
                    paint.setColor(Color.argb(160 - i * 9, 49, 196, 250));
                    canvas.drawLine(cx - x, cy - h, cx - x, cy + h, paint);
                    canvas.drawLine(cx + x, cy - h, cx + x, cy + h, paint);
                }
                paint.setAlpha(255);
                paint.setShader(new LinearGradient(0, cy - dp(26), 0, cy + dp(26),
                        0xff1dccff, 0xff0076ec, Shader.TileMode.CLAMP));
                paint.setStrokeWidth(dp(7));
                for (int i = 0; i < bars.length; i++) {
                    float x = cx + dp((i - 2) * 12), h = dp(bars[i]) / 2f;
                    canvas.drawLine(x, cy - h, x, cy + h, paint);
                }
            }
        };
    }

    private void showLauncher() { showScreen(false, false); }

    private void showScreen(boolean settings, boolean join) {
        stopSearch();
        settingsOpen = settings;
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setFitsSystemWindows(true);
        scroll.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0xff09213d, 0xff061226, 0xff041022}));
        LinearLayout layout = new LinearLayout(this) {
            @Override protected void onMeasure(int width, int height) {
                int inset = Math.max(dp(18), (MeasureSpec.getSize(width) - dp(440)) / 2);
                setPadding(inset, dp(24), inset, dp(24));
                super.onMeasure(width, height);
            }
        };
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        layout.setFocusableInTouchMode(true);
        layout.addView(soundMark(), ViewGroup.LayoutParams.MATCH_PARENT, dp(64));
        add(layout, label("VoxBridge", 34, Color.WHITE, true), 8);
        TextView tagline = label("Habla sin barreras", 17, 0xff31c4fa, false);
        add(layout, tagline, 2);

        String saved = savedServer();
        if (!settings) {
            tagline.setPadding(0, 0, 0, dp(16));
            option(layout, "Llamada VoxBridge", saved.isEmpty() ? "Configura tu servidor para entrar" : saved,
                    android.R.drawable.ic_menu_call, () -> launch("/mobile/call.html"));
            option(layout, "Asistir a una reunión", "Subtítulos · En persona o con otro dispositivo",
                    android.R.drawable.ic_btn_speak_now, () -> launch("/mobile/listen.html#meeting"));
            option(layout, "Escuchar y traducir", "Audio externo · Texto y voz",
                    android.R.drawable.ic_lock_silent_mode_off, () -> launch("/mobile/listen.html"));
            option(layout, "Mi PC", "Vinculación · Subtítulos y control",
                    android.R.drawable.ic_menu_share, () -> launch("/mobile/listen.html#pair"));
            Button settingsButton = new Button(this, null, android.R.attr.borderlessButtonStyle);
            settingsButton.setText("Configuración");
            settingsButton.setAllCaps(false);
            settingsButton.setTextColor(0xff31c4fa);
            settingsButton.setOnClickListener(v -> showScreen(true, false));
            add(layout, settingsButton, 16);
            scroll.addView(layout);
            setContentView(scroll);
            return;
        }

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(18), dp(20), dp(18), dp(20));
        card.setBackground(rounded(0xff102440, 0xff345477, 18));
        add(layout, card, 32);
        TextView title = label("Configuración", 21, Color.WHITE, true);
        title.setGravity(Gravity.START);
        add(card, title, 0);
        TextView address = label("Dirección del servidor", 14, 0xffc1d3eb, true);
        address.setGravity(Gravity.START);
        add(card, address, 18);
        EditText host = new EditText(this);
        host.setId(View.generateViewId());
        address.setLabelFor(host.getId());
        host.setSingleLine(true);
        host.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        host.setImeOptions(EditorInfo.IME_ACTION_GO);
        host.setHint("https://servidor:9443");
        host.setText(saved);
        host.setTextSize(16);
        host.setTextColor(Color.WHITE);
        host.setHintTextColor(0xffa8bdd9);
        host.setBackground(rounded(0xff08182e, 0xff45698f, 12));
        host.setPadding(dp(12), dp(12), dp(12), dp(12));
        host.setMinHeight(dp(52));
        add(card, host, 7);
        Button find = new Button(this, null, android.R.attr.borderlessButtonStyle);
        find.setText("Buscar PC en la red");
        find.setAllCaps(false);
        find.setTextColor(0xff31c4fa);
        find.setOnClickListener(v -> search(host, find));
        add(card, find, 6);
        TextView error = label("Usa una dirección HTTPS sin credenciales, rutas ni parámetros.", 14, 0xffffaabb, false);
        error.setGravity(Gravity.START);
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        error.setVisibility(View.GONE);
        add(card, error, 6);
        host.setOnFocusChangeListener((v, focused) -> host.setBackground(rounded(0xff08182e,
                error.isShown() ? 0xffffaabb : focused ? 0xff31c4fa : 0xff45698f, 12)));
        host.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable s) {
                if (error.getVisibility() == View.VISIBLE) {
                    error.setVisibility(View.GONE);
                    host.setBackground(rounded(0xff08182e, 0xff31c4fa, 12));
                }
            }
        });
        Button connect = new Button(this);
        connect.setText(join ? "Guardar y conectar" : "Guardar");
        connect.setAllCaps(false);
        connect.setTextSize(17);
        connect.setTextColor(Color.WHITE);
        connect.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        connect.setMinHeight(dp(54));
        connect.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x33ffffff),
                rounded(0xff0665dc, 0xff409cff, 12), null));
        add(card, connect, 16);
        add(layout, label("Usa solo la dirección HTTPS de tu equipo o de tu organización.", 14, 0xffb9c9de, false), 18);
        host.setOnEditorActionListener((v, action, event) ->
                action == EditorInfo.IME_ACTION_GO && connect.performClick());
        connect.setOnClickListener(v -> {
            try {
                origin = validate(host.getText().toString());
                getPreferences(MODE_PRIVATE).edit().putString(SERVER, origin.toString()).apply();
                if (join) openClient(); else showLauncher();
            } catch (IllegalArgumentException | java.net.URISyntaxException ex) {
                error.setVisibility(View.VISIBLE);
                host.setBackground(rounded(0xff08182e, 0xffffaabb, 12));
                host.requestFocus();
                error.post(() -> error.requestRectangleOnScreen(
                        new android.graphics.Rect(0, 0, error.getWidth(), error.getHeight())));
            }
        });
        Button back = new Button(this, null, android.R.attr.borderlessButtonStyle);
        back.setText("Volver al inicio");
        back.setAllCaps(false);
        back.setOnClickListener(v -> showLauncher());
        add(layout, back, 12);
        if (!saved.isEmpty()) {
            Button forget = new Button(this, null, android.R.attr.borderlessButtonStyle);
            forget.setText("Olvidar servidor");
            forget.setTextColor(0xffffaabb);
            forget.setAllCaps(false);
            forget.setOnClickListener(v -> {
                getPreferences(MODE_PRIVATE).edit().remove(SERVER).apply();
                origin = null;
                showLauncher();
            });
            add(layout, forget, 0);
        }
        scroll.addView(layout);
        setContentView(scroll);
    }

    private int port(URI uri) { return uri.getPort() < 0 ? 443 : uri.getPort(); }
    private boolean allowed(String value) {
        if (origin == null || value == null) return false;
        try {
            URI uri = new URI(value);
            return "https".equals(uri.getScheme()) && uri.getUserInfo() == null &&
                    origin.getHost().equalsIgnoreCase(uri.getHost()) && port(origin) == port(uri);
        } catch (Exception ex) { return false; }
    }

    private void openClient() {
        stopSearch();
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(6, 18, 38));
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setMediaPlaybackRequiresUserGesture(true);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (allowed(request.getUrl().toString())) return false;
                // A blocked web navigation must not leave a silent dark screen.
                String scheme = request.getUrl().getScheme();
                if (request.isForMainFrame() && ("https".equals(scheme) || "http".equals(scheme)))
                    runOnUiThread(() -> showLoadFailure(view, false));
                return true;
            }
            // A failed load must never leave a silent dark screen: show the cause.
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) runOnUiThread(() -> showLoadFailure(view, false));
            }
            @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
                // Never trust an unverified certificate; explain and let the user retry.
                handler.cancel();
                runOnUiThread(() -> showLoadFailure(view, true));
            }
            @Override public void onReceivedHttpAuthRequest(WebView view, HttpAuthHandler handler, String host, String realm) {
                handler.cancel();
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onPermissionRequest(PermissionRequest request) {
                runOnUiThread(() -> {
                    if (!allowed(request.getOrigin().toString()) || request.getResources().length != 1 ||
                        !PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(request.getResources()[0])) {
                        request.deny(); return;
                    }
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE}); return;
                    }
                    if (pending != null) { request.deny(); return; }
                    pending = request; runtimePermission = true;
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC_REQUEST);
                });
            }
            @Override public void onPermissionRequestCanceled(PermissionRequest request) {
                if (pending == request) pending = null;
            }
        });
        setContentView(web, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadUrl(origin.toString() + destination);
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code != MIC_REQUEST) return;
        runtimePermission = false;
        PermissionRequest request = pending; pending = null;
        if (request != null) {
            if (web != null && allowed(request.getOrigin().toString()) && grants.length == 1 && grants[0] == PackageManager.PERMISSION_GRANTED)
                request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            else request.deny();
        }
    }

    private void showLoadFailure(WebView view, boolean certificate) {
        if (view != web || web == null) return;
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        layout.setPadding(dp(24), dp(24), dp(24), dp(24));
        layout.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0xff09213d, 0xff061226, 0xff041022}));
        TextView title = label(certificate ? "Certificado no confiado" : "No se pudo conectar", 22, Color.WHITE, true);
        add(layout, title, 0);
        TextView detail = label(certificate
                        ? "El teléfono todavía no confía en el certificado del servidor. Descárgalo con el botón siguiente, comprueba su origen en el PC e instálalo para darle confianza."
                        : "Revisa que el servidor esté iniciado y que la dirección sea correcta.", 15, 0xffc1d3eb, false);
        detail.setGravity(Gravity.START);
        add(layout, detail, 12);
        if (certificate && origin != null) {
            // One tap instead of typing the address: the browser opens the
            // server's public certificate URL and handles the download itself.
            final URI from = origin;
            Button download = new Button(this);
            download.setText("Descargar certificado");
            download.setAllCaps(false);
            download.setTextColor(Color.WHITE);
            download.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
            download.setMinHeight(dp(52));
            download.setBackground(new android.graphics.drawable.RippleDrawable(
                    android.content.res.ColorStateList.valueOf(0x33ffffff),
                    rounded(0xff0665dc, 0xff409cff, 12), null));
            download.setOnClickListener(v -> {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(from + "/ca.crt")));
                } catch (ActivityNotFoundException noBrowser) {
                    // No browser to hand off to; the card stays for retry or back.
                }
            });
            add(layout, download, 16);
        }
        Button retry = new Button(this);
        retry.setText("Reintentar");
        retry.setAllCaps(false);
        retry.setTextColor(Color.WHITE);
        retry.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        retry.setMinHeight(dp(52));
        retry.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x33ffffff),
                rounded(0xff0665dc, 0xff409cff, 12), null));
        retry.setOnClickListener(v -> { closeClient(); openClient(); });
        add(layout, retry, 16);
        Button back = new Button(this, null, android.R.attr.borderlessButtonStyle);
        back.setText("Volver al inicio");
        back.setAllCaps(false);
        back.setTextColor(0xff31c4fa);
        back.setOnClickListener(v -> { closeClient(); showLauncher(); });
        add(layout, back, 8);
        setContentView(layout, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void closeClient() {
        if (pending != null) { pending.deny(); pending = null; }
        if (web != null) {
            web.stopLoading(); web.loadUrl("about:blank");
            ViewGroup parent = (ViewGroup) web.getParent();
            if (parent != null) parent.removeView(web);
            web.destroy(); web = null;
        }
    }

    @Override public void onBackPressed() {
        if (web != null) { closeClient(); showLauncher(); } else if (settingsOpen) showLauncher(); else super.onBackPressed();
    }
    @Override protected void onStop() {
        super.onStop();
        stopSearch();
        // No hidden/background audio capture. The system permission sheet is exempt.
        if (web != null && !runtimePermission) { closeClient(); showLauncher(); }
    }
    @Override protected void onDestroy() { closeClient(); super.onDestroy(); }
}
