package com.voxbridge.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.view.ViewGroup;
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
    private void showLauncher() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(20), dp(24), dp(20), dp(24));
        layout.setBackgroundColor(Color.rgb(6, 18, 38));
        TextView title = new TextView(this);
        title.setText("VoxBridge"); title.setTextSize(32); title.setTypeface(Typeface.DEFAULT, Typeface.BOLD); title.setTextColor(Color.WHITE);
        layout.addView(title);
        TextView info = new TextView(this);
        info.setText("Conecta al servidor personal de VoxBridge por HTTPS. Comprueba que pertenece a tu equipo o a tu organización.");
        info.setTextColor(Color.rgb(174, 189, 212)); info.setTextSize(16); info.setPadding(0, dp(16), 0, dp(24));
        layout.addView(info);
        EditText host = new EditText(this);
        host.setSingleLine(true); host.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        host.setHint("https://voxbridge.example:9443"); host.setText(previousHost);
        host.setTextColor(Color.WHITE); host.setHintTextColor(Color.rgb(173, 195, 220));
        host.setBackground(rounded(Color.rgb(19, 41, 69), Color.rgb(69, 105, 143), 10));
        host.setPadding(dp(12), dp(12), dp(12), dp(12));
        host.setMinHeight(dp(48)); layout.addView(host);
        Button connect = new Button(this); connect.setText("Conectar"); connect.setAllCaps(false);
        connect.setTextColor(Color.WHITE); connect.setTextSize(17); connect.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        connect.setBackground(rounded(Color.rgb(3, 112, 249), Color.rgb(64, 176, 255), 12));
        LinearLayout.LayoutParams buttonParams = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(54));
        buttonParams.topMargin = dp(14); layout.addView(connect, buttonParams);
        TextView error = new TextView(this); error.setTextColor(Color.rgb(255, 170, 185)); layout.addView(error);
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
            } catch (Exception ex) { error.setText("URL HTTPS inválida. No se permiten credenciales ni rutas."); }
        });
        ScrollView scroll = new ScrollView(this); scroll.setFillViewport(true); scroll.addView(layout); setContentView(scroll);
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
