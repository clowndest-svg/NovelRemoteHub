package com.moshushuge.reader;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.view.KeyEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

/**
 * 墨枢书阁 Android 原生主界面：
 * 温润纸白浅色壳层 + 持久化 Cookie WebView + 物理返回多层出栈 + 音量键翻页 + DownloadManager 真下载 + 原生自动解析更新。
 */
public final class MainActivity extends Activity {
    private static final String HOME_URL = "https://scientificexploration.art/novel/";
    private static final int FILE_CHOOSER_REQ = 4091;

    private FrameLayout rootContainer;
    private WebView webView;
    private AppUpdater updater;
    private ValueCallback<Uri[]> filePathCallback;
    private volatile boolean volumeTurnEnabled = false;
    private long lastBackPressAt = 0L;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        rootContainer = new FrameLayout(this);
        rootContainer.setBackgroundColor(Color.parseColor("#FFFFFF"));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#F6F7F9"));
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        rootContainer.addView(
                webView,
                new FrameLayout.LayoutParams(
                        FrameLayout.LayoutParams.MATCH_PARENT,
                        FrameLayout.LayoutParams.MATCH_PARENT
                )
        );
        setContentView(rootContainer);
        // 须在 setContentView 挂载窗口后再配置系统栏外观与安全区监听，确保 WindowInsetsController 与 requestApplyInsets 生效
        configureWindowChrome();
        applySafeAreaInsets(rootContainer);

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(webView, false);

        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(true);
        ws.setUseWideViewPort(true);
        ws.setLoadWithOverviewMode(true);
        ws.setTextZoom(100);
        ws.setSupportZoom(false);
        ws.setBuiltInZoomControls(false);
        ws.setDisplayZoomControls(false);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        ws.setUserAgentString(
                ws.getUserAgentString()
                        + " MoShuShuGeApp/" + BuildConfig.VERSION_NAME
                        + " NovelRemoteHubApp/" + BuildConfig.VERSION_NAME
        );

        NativeBridge bridge = new NativeBridge();
        webView.addJavascriptInterface(bridge, "MoShuNative");
        webView.addJavascriptInterface(bridge, "TangManGeNative");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String scheme = (uri != null && uri.getScheme() != null) ? uri.getScheme().toLowerCase() : "";
                String host = (uri != null && uri.getHost() != null) ? uri.getHost().toLowerCase() : "";
                if (("https".equals(scheme) || "http".equals(scheme))
                        && ("scientificexploration.art".equals(host) || "www.scientificexploration.art".equals(host))) {
                    return false;
                }
                if (uri != null && ("https".equals(scheme) || "http".equals(scheme))) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    } catch (Exception ignored) {
                    }
                    return true;
                }
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                super.onPageStarted(view, url, favicon);
                // 页面重载时复位原生桥状态，防止音量键拦截、屏幕常亮或深色状态栏残留
                volumeTurnEnabled = false;
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                applySystemBarAppearance(false, "#FFFFFF");
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                CookieManager.getInstance().flush();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request != null && request.isForMainFrame()) {
                    Toast.makeText(MainActivity.this, "网络连接异常，请检查网络后下拉或重新打开", Toast.LENGTH_SHORT).show();
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    Intent intent = params.createIntent();
                    startActivityForResult(intent, FILE_CHOOSER_REQ);
                    return true;
                } catch (Exception e) {
                    filePathCallback = null;
                    return false;
                }
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition, String mimetype, long contentLength) {
                if (url == null || (!url.startsWith("https://") && !url.startsWith("http://"))) {
                    Toast.makeText(MainActivity.this, "暂不支持该下载协议", Toast.LENGTH_SHORT).show();
                    return;
                }
                try {
                    DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                    String cookie = CookieManager.getInstance().getCookie(url);
                    if (cookie != null && !cookie.isEmpty()) {
                        req.addRequestHeader("Cookie", cookie);
                    }
                    req.addRequestHeader("User-Agent", userAgent);
                    String filename = URLUtil.guessFileName(url, contentDisposition, mimetype);
                    req.setTitle(filename);
                    req.setDescription("墨枢书阁下载任务");
                    req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, filename);
                    DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                    if (dm != null) {
                        dm.enqueue(req);
                        Toast.makeText(MainActivity.this, "已开始下载：" + filename, Toast.LENGTH_SHORT).show();
                    }
                } catch (Exception e) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                    } catch (Exception ignored) {
                    }
                }
            }
        });

        updater = new AppUpdater(this);
        webView.loadUrl(HOME_URL);
        updater.checkOnStartup();
    }

    @SuppressWarnings("deprecation")
    private void applySafeAreaInsets(final View container) {
        container.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
            @Override
            public WindowInsets onApplyWindowInsets(View v, WindowInsets insets) {
                int left = 0;
                int top = 0;
                int right = 0;
                int bottom = 0;
                if (Build.VERSION.SDK_INT >= 30) {
                    android.graphics.Insets sys = insets.getInsets(
                            WindowInsets.Type.systemBars()
                                    | WindowInsets.Type.displayCutout()
                                    | WindowInsets.Type.ime()
                    );
                    left = sys.left;
                    top = sys.top;
                    right = sys.right;
                    bottom = sys.bottom;
                    v.setPadding(left, top, right, bottom);
                    // 消费系统安全区 insets，避免 WebView 再次注入 env(safe-area-inset-*) 导致顶栏双倍留白
                    return WindowInsets.CONSUMED;
                } else {
                    left = insets.getSystemWindowInsetLeft();
                    top = insets.getSystemWindowInsetTop();
                    right = insets.getSystemWindowInsetRight();
                    bottom = insets.getSystemWindowInsetBottom();
                    v.setPadding(left, top, right, bottom);
                    return insets.consumeSystemWindowInsets();
                }
            }
        });
        container.requestApplyInsets();
    }

    @SuppressWarnings("deprecation")
    private void configureWindowChrome() {
        Window win = getWindow();
        win.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
        if (Build.VERSION.SDK_INT >= 30) {
            // 统一 Android 11–15 全面屏绘制行为：由 rootContainer 唯一承载安全区与软键盘内边距，消除机型差异与双倍留白
            win.setDecorFitsSystemWindows(false);
            win.setStatusBarColor(Color.TRANSPARENT);
            win.setNavigationBarColor(Color.TRANSPARENT);
            win.setNavigationBarContrastEnforced(false);
            WindowManager.LayoutParams lp = win.getAttributes();
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
            win.setAttributes(lp);
            View decor = win.getDecorView();
            if (decor != null && decor.getWindowInsetsController() != null) {
                int mask = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                decor.getWindowInsetsController().setSystemBarsAppearance(mask, mask);
            }
        } else {
            applySystemBarAppearance(false, "#FFFFFF");
            if (Build.VERSION.SDK_INT >= 28) {
                WindowManager.LayoutParams lp = win.getAttributes();
                lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
                win.setAttributes(lp);
            }
        }
    }

    @SuppressWarnings("deprecation")
    private void applySystemBarAppearance(boolean isDark, String bgHex) {
        int parsedBg = isDark ? Color.parseColor("#141416") : Color.parseColor("#FFFFFF");
        if (bgHex != null && bgHex.startsWith("#")) {
            try {
                parsedBg = Color.parseColor(bgHex);
            } catch (IllegalArgumentException ignored) {
            }
        }
        if (rootContainer != null) {
            rootContainer.setBackgroundColor(parsedBg);
        }
        Window win = getWindow();
        View decor = win != null ? win.getDecorView() : null;
        if (Build.VERSION.SDK_INT >= 30 && decor != null && decor.getWindowInsetsController() != null) {
            int mask = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            decor.getWindowInsetsController().setSystemBarsAppearance(isDark ? 0 : mask, mask);
        } else if (win != null) {
            win.setStatusBarColor(parsedBg);
            // Android 8.0+ (API 26+) 才支持浅色导航栏深色图标；API 24-25 保持深色底防白底白图标不可见
            if (Build.VERSION.SDK_INT >= 26) {
                win.setNavigationBarColor(parsedBg);
            } else {
                win.setNavigationBarColor(Color.parseColor("#1A1A1A"));
            }
            if (Build.VERSION.SDK_INT >= 23 && decor != null) {
                int vis = decor.getSystemUiVisibility();
                if (isDark) {
                    vis &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    if (Build.VERSION.SDK_INT >= 26) {
                        vis &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    }
                } else {
                    vis |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    if (Build.VERSION.SDK_INT >= 26) {
                        vis |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    }
                }
                decor.setSystemUiVisibility(vis);
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
        if (updater != null) {
            updater.onResume();
        }
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush();
        if (webView != null) {
            webView.onPause();
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (updater != null) {
            updater.destroy();
        }
        if (webView != null) {
            if (rootContainer != null) {
                rootContainer.removeView(webView);
            }
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == FILE_CHOOSER_REQ && filePathCallback != null) {
            Uri[] result = WebChromeClient.FileChooserParams.parseResult(resultCode, data);
            filePathCallback.onReceiveValue(result);
            filePathCallback = null;
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (volumeTurnEnabled && (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            if (event != null && event.getRepeatCount() > 0) {
                return true;
            }
            final String dir = (keyCode == KeyEvent.KEYCODE_VOLUME_UP) ? "up" : "down";
            if (webView != null) {
                webView.evaluateJavascript(
                        "(function(){return typeof window.__onNativeVolumeKey==='function'?!!window.__onNativeVolumeKey('" + dir + "'):false;})()",
                        null
                );
            }
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (webView == null) {
            super.onBackPressed();
            return;
        }
        webView.evaluateJavascript(
                "(function(){try{return typeof window.__handleNativeBack==='function'?!!window.__handleNativeBack():false;}catch(e){return false;}})()",
                new ValueCallback<String>() {
                    @Override
                    public void onReceiveValue(String value) {
                        if (isFinishing() || isDestroyed() || webView == null) {
                            return;
                        }
                        if ("true".equals(value)) {
                            return;
                        }
                        if (webView.canGoBack()) {
                            webView.goBack();
                            return;
                        }
                        long now = System.currentTimeMillis();
                        if (now - lastBackPressAt < 2000L) {
                            finish();
                        } else {
                            lastBackPressAt = now;
                            Toast.makeText(MainActivity.this, "再按一次退出墨枢书阁", Toast.LENGTH_SHORT).show();
                        }
                    }
                }
        );
    }

    /** 提供给前端 WebView 的原生桥接接口（检查更新、版本查询、屏幕常亮、音量键翻页）。 */
    public final class NativeBridge {
        @JavascriptInterface
        public String getVersionName() {
            return BuildConfig.VERSION_NAME;
        }

        @JavascriptInterface
        public int getVersionCode() {
            return BuildConfig.VERSION_CODE;
        }

        @JavascriptInterface
        public void checkUpdate() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (updater != null) {
                        updater.checkForUpdate(true);
                    }
                }
            });
        }

        @JavascriptInterface
        public void setKeepScreenOn(final boolean keepOn) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (keepOn) {
                        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    } else {
                        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    }
                }
            });
        }

        @JavascriptInterface
        public void setVolumeTurnEnabled(boolean enabled) {
            volumeTurnEnabled = enabled;
        }

        @JavascriptInterface
        public void setSystemBarTheme(final boolean isDark, final String bgHex) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    applySystemBarAppearance(isDark, bgHex);
                }
            });
        }
    }
}
