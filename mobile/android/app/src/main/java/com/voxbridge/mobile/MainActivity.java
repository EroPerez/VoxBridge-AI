package com.voxbridge.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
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
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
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
    private String previousHost = "";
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

    private void showLauncher() {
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
        add(layout, label("Habla sin barreras", 17, 0xff31c4fa, false), 2);

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(18), dp(20), dp(18), dp(20));
        card.setBackground(rounded(0xff102440, 0xff345477, 18));
        add(layout, card, 32);
        TextView title = label("Conecta a tu servidor", 21, Color.WHITE, true);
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
        host.setText(previousHost);
        host.setTextSize(16);
        host.setTextColor(Color.WHITE);
        host.setHintTextColor(0xffa8bdd9);
        host.setBackground(rounded(0xff08182e, 0xff45698f, 12));
        host.setPadding(dp(12), dp(12), dp(12), dp(12));
        host.setMinHeight(dp(52));
        add(card, host, 7);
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
        connect.setText("Conectar");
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
                URI candidate = new URI(host.getText().toString().trim());
                if (!"https".equals(candidate.getScheme()) || candidate.getHost() == null ||
                    candidate.getUserInfo() != null || candidate.getQuery() != null || candidate.getFragment() != null ||
                    (candidate.getPath() != null && !candidate.getPath().isEmpty() && !"/".equals(candidate.getPath()))) {
                    throw new IllegalArgumentException("Introduce únicamente el origen HTTPS del servidor");
                }
                origin = new URI("https", null, candidate.getHost(), candidate.getPort(), null, null, null);
                previousHost = origin.toString(); openClient();
            } catch (Exception ex) {
                error.setVisibility(View.VISIBLE);
                host.setBackground(rounded(0xff08182e, 0xffffaabb, 12));
                host.requestFocus();
                error.post(() -> error.requestRectangleOnScreen(
                        new android.graphics.Rect(0, 0, error.getWidth(), error.getHeight())));
            }
        });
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
                return !allowed(request.getUrl().toString());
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
        web.loadUrl(origin.toString() + "/mobile/");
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
        if (web != null) { closeClient(); showLauncher(); } else super.onBackPressed();
    }
    @Override protected void onStop() {
        super.onStop();
        // No hidden/background audio capture. The system permission sheet is exempt.
        if (web != null && !runtimePermission) { closeClient(); showLauncher(); }
    }
    @Override protected void onDestroy() { closeClient(); super.onDestroy(); }
}
