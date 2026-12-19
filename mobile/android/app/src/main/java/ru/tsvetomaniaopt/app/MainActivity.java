package ru.tsvetomaniaopt.app;

import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import androidx.activity.EdgeToEdge;
import androidx.core.content.ContextCompat;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.BridgeWebViewClient;

public class MainActivity extends BridgeActivity {

    private static final String APK_MIME = "application/vnd.android.package-archive";
    private long apkDownload = -1;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        bridge.setWebViewClient(new Client());
        bridge.getWebView().setDownloadListener(this::download);
        ContextCompat.registerReceiver(this, downloaded, new IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE),
            ContextCompat.RECEIVER_EXPORTED);
    }

    @Override
    public void onDestroy() {
        try { unregisterReceiver(downloaded); } catch (IllegalArgumentException ignored) { }
        super.onDestroy();
    }

    /** Экран «нет связи» — только когда страница правда не загрузилась, и с причиной: сеть или ответ сервера.
     *  Раньше любой ответ с ошибкой (даже 404 или 502 на секунду во время обновления сайта) показывал «нет связи». */
    private class Client extends BridgeWebViewClient {
        Client() { super(bridge); }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (!request.isForMainFrame()) { super.onReceivedError(view, request, error); return; }
            int code = error.getErrorCode();
            if (code == WebViewClient.ERROR_UNSUPPORTED_SCHEME) {  // tg:, intent: и т. п. — остаёмся на странице
                if (view.canGoBack()) view.goBack();
                return;
            }
            showError(view, "net", code, request.getUrl());
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (!request.isForMainFrame()) return;
            showError(view, "http", response.getStatusCode(), request.getUrl());
        }
    }

    private void showError(WebView view, String kind, int code, Uri url) {
        String base = bridge.getErrorUrl();
        if (base == null) return;
        view.loadUrl(base + "?kind=" + kind + "&code=" + code + "&url=" + Uri.encode(url.toString()));
    }

    /** Скачивание из приложения: файл через системные загрузки, APK (обновление приложения) — сразу в установщик. */
    private void download(String url, String userAgent, String disposition, String mime, long length) {
        try {
            String name = URLUtil.guessFileName(url, disposition, mime);
            boolean apk = APK_MIME.equals(mime) || name.endsWith(".apk") || url.contains(".apk");
            if (apk) { mime = APK_MIME; name = "tsvetomania-opt.apk"; }
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url))
                .setMimeType(mime)
                .setTitle(apk ? "Обновление приложения" : name)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .addRequestHeader("User-Agent", userAgent);
            String cookies = CookieManager.getInstance().getCookie(url);
            if (cookies != null) r.addRequestHeader("Cookie", cookies);
            if (apk) r.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, "update-" + System.currentTimeMillis() + ".apk");
            else r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            long id = ((DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE)).enqueue(r);
            if (apk) apkDownload = id;
            Toast.makeText(this, apk ? "Скачиваю обновление…" : "Скачиваю " + name, Toast.LENGTH_SHORT).show();
        } catch (Exception e) {
            Toast.makeText(this, "Не получилось скачать файл", Toast.LENGTH_LONG).show();
        }
    }

    private final BroadcastReceiver downloaded = new BroadcastReceiver() {
        @Override
        public void onReceive(Context ctx, Intent intent) {
            long id = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1);
            if (id == -1 || id != apkDownload) return;
            apkDownload = -1;
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            Uri file = dm.getUriForDownloadedFile(id);
            if (file == null) {
                Toast.makeText(ctx, "Обновление не скачалось — проверьте интернет", Toast.LENGTH_LONG).show();
                return;
            }
            Intent install = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(file, APK_MIME)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            try {
                startActivity(install);
            } catch (Exception e) {
                Toast.makeText(ctx, "Откройте скачанный файл в уведомлении о загрузке", Toast.LENGTH_LONG).show();
            }
        }
    };
}
