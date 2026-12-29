package com.moshushuge.reader;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 墨枢书阁 Android 原生自动更新引擎：
 * 1. 自动访问服务器 `/novel/api/updates/latest` 获取服务端自动解析的 APK 版本与 SHA-256；
 * 2. 严格 HTTPS 白名单 + 禁止降级跳转 + 单调高水位防回滚校验；
 * 3. 流式下载带实时进度条 + SHA-256/包名/版本号强校验 + 引导未知来源安装权限 + 系统安装器无缝覆盖升级。
 */
public final class AppUpdater {
    private static final String ALLOWED_HOST = "scientificexploration.art";
    private static final String ALLOWED_WWW_HOST = "www.scientificexploration.art";
    private static final String UPDATE_API_URL = "https://scientificexploration.art/novel/api/updates/latest";
    private static final int MAX_MANIFEST_BYTES = 256 * 1024;
    private static final long MAX_APK_BYTES = 200L * 1024L * 1024L;
    private static final String PREFS_NAME = "moshu_updater";
    private static final String KEY_HIGH_WATER = "high_water_version_code";

    private final Activity activity;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final SharedPreferences prefs;

    private final AtomicBoolean checking = new AtomicBoolean(false);
    private final AtomicBoolean downloading = new AtomicBoolean(false);
    private final AtomicBoolean cancelled = new AtomicBoolean(false);

    private volatile RemoteApk pendingInstall = null;
    private volatile boolean waitingInstallPermission = false;
    private AlertDialog activeDialog = null;

    public static final class RemoteApk {
        public final String version;
        public final long versionCode;
        public final String filename;
        public final long size;
        public final String sha256;
        public final String notes;
        public final String downloadUrl;

        public RemoteApk(String version, long versionCode, String filename, long size, String sha256, String notes, String downloadUrl) {
            this.version = version;
            this.versionCode = versionCode;
            this.filename = filename;
            this.size = size;
            this.sha256 = sha256;
            this.notes = notes;
            this.downloadUrl = downloadUrl;
        }
    }

    public AppUpdater(Activity activity) {
        this.activity = activity;
        this.prefs = activity.getSharedPreferences(PREFS_NAME, Activity.MODE_PRIVATE);
    }

    public void checkOnStartup() {
        mainHandler.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!activity.isFinishing() && !activity.isDestroyed()) {
                    checkForUpdate(false);
                }
            }
        }, 2500L);
    }

    public void onResume() {
        if (waitingInstallPermission) {
            waitingInstallPermission = false;
            RemoteApk target = pendingInstall;
            if (target != null) {
                if (Build.VERSION.SDK_INT < 26 || activity.getPackageManager().canRequestPackageInstalls()) {
                    launchInstaller(target);
                } else {
                    toast("未开启安装权限，可在系统设置允许后重新点检查更新安装");
                }
            }
        }
    }

    public void destroy() {
        cancelled.set(true);
        dismissDialog();
        executor.shutdownNow();
    }

    public void checkForUpdate(final boolean manual) {
        if (downloading.get()) {
            if (manual) {
                toast("正在下载新版安装包，请稍候…");
            }
            return;
        }
        if (!checking.compareAndSet(false, true)) {
            if (manual) {
                toast("正在检查更新，请稍候…");
            }
            return;
        }
        if (manual) {
            toast("正在检查服务器最新安装包…");
        }
        executor.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    String raw = httpGetUtf8(UPDATE_API_URL);
                    JSONObject doc = new JSONObject(raw);
                    if (!doc.optBoolean("ok", false)) {
                        throw new IOException("更新清单格式无效");
                    }
                    JSONObject androidObj = doc.optJSONObject("android");
                    if (androidObj == null) {
                        if (manual) {
                            postToast("当前已是最新版本 v" + BuildConfig.VERSION_NAME);
                        }
                        return;
                    }
                    String version = androidObj.optString("version", "").trim();
                    long versionCode = androidObj.optLong("version_code", 0L);
                    String filename = androidObj.optString("filename", "").trim();
                    long size = androidObj.optLong("size", 0L);
                    String sha256 = androidObj.optString("sha256", "").trim().toLowerCase(Locale.US);
                    String notes = androidObj.optString("notes", "").trim();
                    String dlPath = androidObj.optString("download_path", "").trim();

                    if (version.isEmpty() || versionCode <= 0 || filename.isEmpty() || size <= 1024 || size > MAX_APK_BYTES || !sha256.matches("[0-9a-f]{64}")) {
                        throw new IOException("服务器安装包校验元数据异常");
                    }
                    String dlUrl = dlPath.startsWith("https://")
                            ? dlPath
                            : ("https://" + ALLOWED_HOST + (dlPath.startsWith("/") ? dlPath : ("/novel/api/updates/download/android/" + Uri.encode(filename))));
                    validateHttpsUrl(dlUrl);

                    long currentCode = getInstalledVersionCode();
                    long highWater = Math.max(currentCode, prefs.getLong(KEY_HIGH_WATER, currentCode));
                    if (versionCode < highWater || versionCode <= currentCode) {
                        if (manual) {
                            postToast("当前已是最新版本 v" + BuildConfig.VERSION_NAME);
                        }
                        return;
                    }

                    prefs.edit().putLong(KEY_HIGH_WATER, versionCode).apply();
                    final RemoteApk remote = new RemoteApk(
                            version,
                            versionCode,
                            filename,
                            size,
                            sha256,
                            notes.isEmpty() ? ("墨枢书阁 v" + version + " 新版安装包已就绪，升级保留设备绑定与阅读缓存。") : notes,
                            dlUrl
                    );

                    // 若本地已下载且校验一致，直接提示安装
                    final boolean alreadyReady = isStagedApkValid(remote);
                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            if (!activity.isFinishing() && !activity.isDestroyed()) {
                                showUpdatePrompt(remote, alreadyReady);
                            }
                        }
                    });
                } catch (final Exception e) {
                    if (manual) {
                        postToast("检查更新失败：" + safeMessage(e));
                    }
                } finally {
                    checking.set(false);
                }
            }
        });
    }

    private static String formatBytes(long bytes) {
        if (bytes < 1024L * 1024L) {
            return String.format(Locale.US, "%.1f KB", Math.max(0L, bytes) / 1024.0);
        }
        return String.format(Locale.US, "%.2f MB", bytes / (1024.0 * 1024.0));
    }

    private void showUpdatePrompt(final RemoteApk remote, final boolean alreadyReady) {
        dismissDialog();
        String body = String.format(
                Locale.US,
                "当前版本：v%s\n最新版本：v%s（%s）\n\n%s\n\n升级覆盖安装将完整保留设备绑定与阅读进度。",
                BuildConfig.VERSION_NAME,
                remote.version,
                formatBytes(remote.size),
                remote.notes
        );

        AlertDialog.Builder builder = new AlertDialog.Builder(activity)
                .setTitle(alreadyReady ? ("新版 v" + remote.version + " 已就绪") : ("发现新版本 v" + remote.version))
                .setMessage(body)
                .setNegativeButton("稍后", null)
                .setPositiveButton(alreadyReady ? "立即安装" : "立即下载更新", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        if (alreadyReady) {
                            installVerifiedApk(remote);
                        } else {
                            startDownload(remote);
                        }
                    }
                });
        activeDialog = builder.create();
        activeDialog.show();
    }

    private void startDownload(final RemoteApk remote) {
        if (!downloading.compareAndSet(false, true)) {
            return;
        }
        cancelled.set(false);
        dismissDialog();

        final int pad = (int) (20 * activity.getResources().getDisplayMetrics().density);
        LinearLayout box = new LinearLayout(activity);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad / 2, pad, pad / 2);

        final TextView statusText = new TextView(activity);
        statusText.setText("正在连接服务器下载 v" + remote.version + "…");
        statusText.setTextSize(14f);
        statusText.setPadding(0, 0, 0, pad / 2);

        final ProgressBar bar = new ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        bar.setProgress(0);
        bar.setIndeterminate(false);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
        );
        lp.gravity = Gravity.CENTER_HORIZONTAL;
        box.addView(statusText);
        box.addView(bar, lp);

        activeDialog = new AlertDialog.Builder(activity)
                .setTitle("正在下载更新")
                .setView(box)
                .setCancelable(false)
                .setNegativeButton("取消", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        cancelled.set(true);
                    }
                })
                .create();
        activeDialog.show();

        executor.execute(new Runnable() {
            @Override
            public void run() {
                File targetFile = ApkFileProvider.getUpdateFile(activity);
                File dir = targetFile.getParentFile();
                if (dir != null && !dir.exists()) {
                    dir.mkdirs();
                }
                File partFile = new File(dir, "update.apk.part");
                try {
                    if (partFile.exists()) {
                        partFile.delete();
                    }
                    HttpURLConnection conn = openSafeHttpsConnection(remote.downloadUrl, 30000);
                    try {
                        MessageDigest md = MessageDigest.getInstance("SHA-256");
                        long received = 0L;
                        int lastPct = -1;
                        byte[] buf = new byte[32768];
                        try (InputStream in = new BufferedInputStream(conn.getInputStream());
                             FileOutputStream out = new FileOutputStream(partFile)) {
                            int n;
                            while ((n = in.read(buf)) != -1) {
                                if (cancelled.get()) {
                                    throw new IOException("已取消下载");
                                }
                                received += n;
                                if (received > Math.max(remote.size, MAX_APK_BYTES)) {
                                    throw new IOException("安装包体积超出预期");
                                }
                                out.write(buf, 0, n);
                                md.update(buf, 0, n);
                                final int pct = (int) Math.min(99L, (received * 100L) / Math.max(1L, remote.size));
                                if (pct != lastPct) {
                                    lastPct = pct;
                                    final long rNow = received;
                                    mainHandler.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            bar.setProgress(pct);
                                            statusText.setText(String.format(
                                                    Locale.US,
                                                    "正在下载 v%s · %d%%（%s / %s）",
                                                    remote.version,
                                                    pct,
                                                    formatBytes(rNow),
                                                    formatBytes(remote.size)
                                            ));
                                        }
                                    });
                                }
                            }
                        }

                        if (received != remote.size) {
                            throw new IOException("下载体积不完整，请重试");
                        }
                        String actualSha = bytesToHex(md.digest());
                        if (!actualSha.equalsIgnoreCase(remote.sha256)) {
                            throw new IOException("SHA-256 校验未通过，已拦截安装");
                        }
                        validateApkArchive(partFile, remote);

                        if (targetFile.exists()) {
                            targetFile.delete();
                        }
                        if (!partFile.renameTo(targetFile)) {
                            throw new IOException("写入更新文件失败");
                        }
                    } finally {
                        conn.disconnect();
                    }

                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            dismissDialog();
                            installVerifiedApk(remote);
                        }
                    });
                } catch (final Exception e) {
                    if (partFile.exists()) {
                        partFile.delete();
                    }
                    final boolean wasCancelled = cancelled.get();
                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            dismissDialog();
                            if (wasCancelled) {
                                toast("已取消更新下载");
                            } else {
                                toast("下载或校验失败：" + safeMessage(e));
                            }
                        }
                    });
                } finally {
                    downloading.set(false);
                }
            }
        });
    }

    private void installVerifiedApk(final RemoteApk remote) {
        if (activity.isFinishing() || activity.isDestroyed()) {
            return;
        }
        pendingInstall = remote;
        if (Build.VERSION.SDK_INT >= 26 && !activity.getPackageManager().canRequestPackageInstalls()) {
            new AlertDialog.Builder(activity)
                    .setTitle("需要允许安装应用")
                    .setMessage("请在接下来的系统页面中开启「允许来自此来源的应用」，返回后将自动继续安装 v" + remote.version + "。")
                    .setNegativeButton("取消", null)
                    .setPositiveButton("去开启", new android.content.DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(android.content.DialogInterface dialog, int which) {
                            try {
                                waitingInstallPermission = true;
                                Intent permIntent = new Intent(
                                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                        Uri.parse("package:" + activity.getPackageName())
                                );
                                activity.startActivity(permIntent);
                            } catch (Exception ex) {
                                waitingInstallPermission = false;
                                toast("无法打开安装权限设置：" + safeMessage(ex));
                            }
                        }
                    })
                    .show();
            return;
        }
        launchInstaller(remote);
    }

    private void launchInstaller(RemoteApk remote) {
        try {
            File apk = ApkFileProvider.getUpdateFile(activity);
            if (!apk.isFile() || !isStagedApkValid(remote)) {
                toast("安装包复验失败，请重新下载");
                return;
            }
            Uri contentUri = ApkFileProvider.buildUpdateUri();
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(contentUri, "application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            intent.setClipData(ClipData.newRawUri("墨枢书阁更新安装包", contentUri));
            activity.startActivity(intent);
        } catch (Exception e) {
            if (!submitPackageInstallerSession()) {
                toast("无法拉起系统安装器：" + safeMessage(e));
            }
        }
    }

    private boolean submitPackageInstallerSession() {
        File apk = ApkFileProvider.getUpdateFile(activity);
        if (!apk.isFile()) {
            return false;
        }
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        PackageInstaller.Session session = null;
        try {
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setSize(apk.length());
            int sessionId = installer.createSession(params);
            session = installer.openSession(sessionId);
            try (InputStream in = new FileInputStream(apk);
                 OutputStream out = session.openWrite("moshu_update.apk", 0, apk.length())) {
                byte[] buf = new byte[32768];
                int n;
                while ((n = in.read(buf)) != -1) {
                    out.write(buf, 0, n);
                }
                session.fsync(out);
            }
            Intent cb = new Intent(activity, MainActivity.class);
            int flags = Build.VERSION.SDK_INT >= 31
                    ? (PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE)
                    : PendingIntent.FLAG_UPDATE_CURRENT;
            PendingIntent pi = PendingIntent.getActivity(activity, 2026, cb, flags);
            session.commit(pi.getIntentSender());
            toast("已提交系统安装请求，请在确认页完成升级");
            return true;
        } catch (Exception e) {
            if (session != null) {
                try {
                    session.abandon();
                } catch (Exception ignored) {
                }
            }
            return false;
        }
    }

    private boolean isStagedApkValid(RemoteApk remote) {
        File file = ApkFileProvider.getUpdateFile(activity);
        if (!file.isFile() || file.length() != remote.size) {
            return false;
        }
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[32768];
            try (InputStream in = new FileInputStream(file)) {
                int n;
                while ((n = in.read(buf)) != -1) {
                    md.update(buf, 0, n);
                }
            }
            if (!bytesToHex(md.digest()).equalsIgnoreCase(remote.sha256)) {
                return false;
            }
            validateApkArchive(file, remote);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    @SuppressWarnings("deprecation")
    private void validateApkArchive(File apkFile, RemoteApk remote) throws IOException {
        PackageManager pm = activity.getPackageManager();
        PackageInfo info = pm.getPackageArchiveInfo(apkFile.getAbsolutePath(), 0);
        if (info == null) {
            throw new IOException("无法解析 APK 安装包结构");
        }
        if (!activity.getPackageName().equals(info.packageName)) {
            throw new IOException("APK 包名不匹配，已拦截安装");
        }
        long apkCode = (Build.VERSION.SDK_INT >= 28) ? info.getLongVersionCode() : info.versionCode;
        if (apkCode != remote.versionCode || apkCode <= getInstalledVersionCode()) {
            throw new IOException("APK 版本号校验不匹配，已拦截安装");
        }
    }

    @SuppressWarnings("deprecation")
    private long getInstalledVersionCode() {
        try {
            PackageInfo info = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0);
            return (Build.VERSION.SDK_INT >= 28) ? info.getLongVersionCode() : info.versionCode;
        } catch (Exception e) {
            return BuildConfig.VERSION_CODE;
        }
    }

    private static void validateHttpsUrl(String rawUrl) throws IOException {
        URL u = new URL(rawUrl);
        if (!"https".equalsIgnoreCase(u.getProtocol())) {
            throw new IOException("拒绝非 HTTPS 更新连接");
        }
        String host = (u.getHost() == null) ? "" : u.getHost().toLowerCase(Locale.US);
        if (!ALLOWED_HOST.equals(host) && !ALLOWED_WWW_HOST.equals(host)) {
            throw new IOException("更新主机不在白名单中");
        }
    }

    private static HttpURLConnection openSafeHttpsConnection(String rawUrl, int readTimeoutMs) throws IOException {
        String current = rawUrl;
        for (int hops = 0; hops <= 5; hops++) {
            validateHttpsUrl(current);
            HttpURLConnection conn = (HttpURLConnection) new URL(current).openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(12000);
            conn.setReadTimeout(readTimeoutMs);
            conn.setRequestProperty("Cache-Control", "no-cache");
            conn.setRequestProperty("Accept-Encoding", "identity");
            conn.setRequestProperty("User-Agent", "MoShuShuGeApp/" + BuildConfig.VERSION_NAME);
            int code = conn.getResponseCode();
            if (code == HttpURLConnection.HTTP_OK) {
                return conn;
            }
            if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                String loc = conn.getHeaderField("Location");
                conn.disconnect();
                if (loc == null || loc.trim().isEmpty()) {
                    throw new IOException("更新跳转地址缺失");
                }
                current = new URL(new URL(current), loc.trim()).toString();
                continue;
            }
            conn.disconnect();
            throw new IOException("服务器返回 HTTP " + code);
        }
        throw new IOException("更新跳转次数过多");
    }

    private static String httpGetUtf8(String url) throws IOException {
        HttpURLConnection conn = openSafeHttpsConnection(url, 15000);
        try (InputStream in = conn.getInputStream();
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buf = new byte[8192];
            int total = 0;
            int n;
            while ((n = in.read(buf)) != -1) {
                total += n;
                if (total > MAX_MANIFEST_BYTES) {
                    throw new IOException("更新清单体积超出限制");
                }
                out.write(buf, 0, n);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        } finally {
            conn.disconnect();
        }
    }

    private static String bytesToHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(String.format(Locale.US, "%02x", b & 0xff));
        }
        return sb.toString();
    }

    private static String safeMessage(Exception e) {
        String m = e.getMessage();
        return (m == null || m.trim().isEmpty()) ? e.getClass().getSimpleName() : m.trim();
    }

    private void dismissDialog() {
        if (activeDialog != null) {
            try {
                activeDialog.dismiss();
            } catch (Exception ignored) {
            }
            activeDialog = null;
        }
    }

    private void toast(String msg) {
        Toast.makeText(activity, msg, Toast.LENGTH_SHORT).show();
    }

    private void postToast(final String msg) {
        mainHandler.post(new Runnable() {
            @Override
            public void run() {
                if (!activity.isFinishing() && !activity.isDestroyed()) {
                    toast(msg);
                }
            }
        });
    }
}
