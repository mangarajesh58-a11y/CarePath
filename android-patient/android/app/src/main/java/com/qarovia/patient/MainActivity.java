package com.qarovia.patient;

import android.Manifest;
import android.app.Dialog;
import android.app.DownloadManager;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Message;
import android.provider.MediaStore;
import android.util.Base64;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import androidx.activity.OnBackPressedCallback;
import androidx.annotation.NonNull;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.webkit.WebSettingsCompat;
import androidx.webkit.WebViewFeature;
import com.getcapacitor.Bridge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.BridgeWebChromeClient;
import com.getcapacitor.BridgeWebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

public class MainActivity extends BridgeActivity {

    private static final int PERMISSION_REQUEST_CODE = 2001;
    public static final String NOTIFICATION_CHANNEL_ID = "qarovia_patient_alerts_channel";

    private Dialog authPopupDialog;
    private WebView popupWebView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(NativeGoogleAuthPlugin.class);
        super.onCreate(savedInstanceState);

        createNotificationChannel();
        configureWebView();
        registerBackNavigationHandler();
        requestEssentialPermissions();
    }

    private void registerBackNavigationHandler() {
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (authPopupDialog != null && authPopupDialog.isShowing()) {
                    dismissAuthPopup();
                    return;
                }
                WebView webView = getBridge() != null ? getBridge().getWebView() : null;
                if (webView != null && webView.canGoBack()) {
                    webView.goBack();
                } else {
                    setEnabled(false);
                    getOnBackPressedDispatcher().onBackPressed();
                }
            }
        });
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            CharSequence name = "Q-Arovia Patient Alerts";
            String description = "Live OPD queue alerts, token calling announcements, and doctor notifications";
            int importance = NotificationManager.IMPORTANCE_HIGH;
            NotificationChannel channel = new NotificationChannel(NOTIFICATION_CHANNEL_ID, name, importance);
            channel.setDescription(description);
            channel.enableVibration(true);
            channel.enableLights(true);

            NotificationManager notificationManager = getSystemService(NotificationManager.class);
            if (notificationManager != null) {
                notificationManager.createNotificationChannel(channel);
            }
        }
    }

    private void requestEssentialPermissions() {
        List<String> permissionsNeeded = new ArrayList<>();

        // 1. Camera Permission (for prescription and symptom scanning)
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            permissionsNeeded.add(Manifest.permission.CAMERA);
        }

        // 2. Gallery / Photos / Media Permissions
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) { // Android 13+ (API 33+)
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_MEDIA_IMAGES) != PackageManager.PERMISSION_GRANTED) {
                permissionsNeeded.add(Manifest.permission.READ_MEDIA_IMAGES);
            }
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_MEDIA_VIDEO) != PackageManager.PERMISSION_GRANTED) {
                permissionsNeeded.add(Manifest.permission.READ_MEDIA_VIDEO);
            }
        } else { // Android 12 and below
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                permissionsNeeded.add(Manifest.permission.READ_EXTERNAL_STORAGE);
            }
            if (Build.VERSION.SDK_INT <= Build.VERSION_CODES.Q) {
                if (ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                    permissionsNeeded.add(Manifest.permission.WRITE_EXTERNAL_STORAGE);
                }
            }
        }

        // 3. Microphone for AI Voice Consultation
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            permissionsNeeded.add(Manifest.permission.RECORD_AUDIO);
        }

        // 4. Geolocation for Nearby Hospitals & Real-time Distance
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            permissionsNeeded.add(Manifest.permission.ACCESS_FINE_LOCATION);
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            permissionsNeeded.add(Manifest.permission.ACCESS_COARSE_LOCATION);
        }

        // 5. Notifications for Android 13+
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                permissionsNeeded.add(Manifest.permission.POST_NOTIFICATIONS);
            }
        }

        if (!permissionsNeeded.isEmpty()) {
            ActivityCompat.requestPermissions(
                this,
                permissionsNeeded.toArray(new String[0]),
                PERMISSION_REQUEST_CODE
            );
        }
    }

    private void applyOAuthCompatibleWebSettings(WebView targetWebView, boolean enableGeolocation) {
        WebSettings settings = targetWebView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(true);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        if (enableGeolocation) {
            settings.setGeolocationEnabled(true);
        }
        settings.setSupportMultipleWindows(true);
        settings.setJavaScriptCanOpenWindowsAutomatically(true);

        // Clean User-Agent so Google OAuth and payment gateways recognize modern Chrome instead of embedded WebView
        String defaultUa = settings.getUserAgentString();
        if (defaultUa != null) {
            String cleanUa = defaultUa.replace("; wv", "").replaceAll("Version/[0-9.]+\\s*", "");
            settings.setUserAgentString(cleanUa);
        }

        // Prevent Android WebView from sending X-Requested-With header (prevents 403 disallowed_useragent in Google OAuth)
        if (WebViewFeature.isFeatureSupported(WebViewFeature.REQUESTED_WITH_HEADER_ALLOW_LIST)) {
            WebSettingsCompat.setRequestedWithHeaderOriginAllowList(settings, Collections.emptySet());
        }

        // Enable third-party cookies so Google OAuth and payment gateway session cookies persist
        CookieManager cookieManager = CookieManager.getInstance();
        cookieManager.setAcceptCookie(true);
        cookieManager.setAcceptThirdPartyCookies(targetWebView, true);
    }

    private void dismissAuthPopup() {
        CookieManager.getInstance().flush();
        if (authPopupDialog != null && authPopupDialog.isShowing()) {
            authPopupDialog.dismiss();
        }
        if (popupWebView != null) {
            popupWebView.destroy();
            popupWebView = null;
        }
    }

    private void configureWebView() {
        WebView webView = getBridge().getWebView();
        if (webView != null) {
            applyOAuthCompatibleWebSettings(webView, true);
            webView.addJavascriptInterface(new NativeDownloadBridge(), "QaroviaNativeDownload");

            // Handle downloads (prescriptions, medical reports, token slips)
            webView.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) -> {
                if (url != null && url.startsWith("data:")) {
                    saveDataUrlToDownloads(url, mimetype, URLUtil.guessFileName(url, contentDisposition, mimetype));
                    return;
                }
                if (url != null && url.startsWith("blob:")) {
                    String safeHint = (contentDisposition != null && !contentDisposition.isEmpty())
                        ? URLUtil.guessFileName(url, contentDisposition, mimetype)
                        : ("qarovia-download-" + System.currentTimeMillis());
                    String js = "(function(){fetch('" + url.replace("'", "\\'") + "').then(r=>r.blob()).then(b=>{var rd=new FileReader();rd.onloadend=function(){if(window.QaroviaNativeDownload)window.QaroviaNativeDownload.saveBase64File(String(rd.result||''),b.type||'" + (mimetype != null ? mimetype.replace("'", "") : "application/octet-stream") + "','" + safeHint.replace("'", "") + "');};rd.readAsDataURL(b);}).catch(function(){});})();";
                    webView.post(() -> webView.evaluateJavascript(js, null));
                    return;
                }
                try {
                    DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
                    request.setMimeType(mimetype);
                    String cookies = CookieManager.getInstance().getCookie(url);
                    if (cookies != null) {
                        request.addRequestHeader("cookie", cookies);
                    }
                    request.addRequestHeader("User-Agent", userAgent);
                    request.setDescription("Downloading medical document...");
                    String fileName = URLUtil.guessFileName(url, contentDisposition, mimetype);
                    request.setTitle(fileName);
                    request.allowScanningByMediaScanner();
                    request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName);

                    DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                    if (dm != null) {
                        dm.enqueue(request);
                        Toast.makeText(getApplicationContext(), "Downloading: " + fileName, Toast.LENGTH_SHORT).show();
                    }
                } catch (Exception e) {
                    try {
                        Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                        startActivity(intent);
                    } catch (Exception ex) {
                        Toast.makeText(getApplicationContext(), "Unable to download file.", Toast.LENGTH_SHORT).show();
                    }
                }
            });

            // Set custom chrome client for OAuth popups and camera / file picker
            webView.setWebChromeClient(new CustomChromeClient(getBridge()));

            // Intercept external schemes (UPI apps, phonepe, gpay, paytm, tel, mailto) on main WebView
            webView.setWebViewClient(new CustomBridgeWebViewClient(getBridge()));
        }
    }

    private class CustomBridgeWebViewClient extends BridgeWebViewClient {
        public CustomBridgeWebViewClient(Bridge bridge) {
            super(bridge);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            String url = request.getUrl().toString();
            if (handleExternalSchemes(url)) {
                return true;
            }
            return super.shouldOverrideUrlLoading(view, request);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, String url) {
            if (handleExternalSchemes(url)) {
                return true;
            }
            return super.shouldOverrideUrlLoading(view, url);
        }
    }

    private class CustomChromeClient extends BridgeWebChromeClient {
        public CustomChromeClient(Bridge bridge) {
            super(bridge);
        }

        @Override
        public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            dismissAuthPopup();

            popupWebView = new WebView(MainActivity.this);
            applyOAuthCompatibleWebSettings(popupWebView, false);

            final boolean[] hasLoadedRealUrl = { false };

            authPopupDialog = new Dialog(MainActivity.this, android.R.style.Theme_DeviceDefault_Light_NoActionBar_Fullscreen);
            authPopupDialog.setContentView(popupWebView, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            ));
            authPopupDialog.setCancelable(true);
            authPopupDialog.setOnCancelListener(d -> dismissAuthPopup());

            popupWebView.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onCloseWindow(WebView window) {
                    dismissAuthPopup();
                }

                @Override
                public boolean onCreateWindow(WebView v, boolean isDlg, boolean isGesture, Message childMsg) {
                    if (childMsg != null && childMsg.obj instanceof WebView.WebViewTransport) {
                        ((WebView.WebViewTransport) childMsg.obj).setWebView(popupWebView);
                        childMsg.sendToTarget();
                        return true;
                    }
                    return false;
                }
            });

            popupWebView.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    String url = request.getUrl().toString();
                    if (handleExternalSchemes(url)) {
                        return true;
                    }
                    return false;
                }

                @Override
                public void onPageFinished(WebView view, String url) {
                    super.onPageFinished(view, url);
                    if (url != null && !"about:blank".equalsIgnoreCase(url)) {
                        hasLoadedRealUrl[0] = true;
                    }
                    if (url != null && (url.contains("oauth2/close") || url.contains("gsi/close") || (hasLoadedRealUrl[0] && "about:blank".equalsIgnoreCase(url)))) {
                        dismissAuthPopup();
                    }
                }
            });

            authPopupDialog.show();

            WebView.WebViewTransport transport = (WebView.WebViewTransport) resultMsg.obj;
            transport.setWebView(popupWebView);
            resultMsg.sendToTarget();
            return true;
        }

        @Override
        public void onCloseWindow(WebView window) {
            dismissAuthPopup();
            super.onCloseWindow(window);
        }
    }

    private boolean handleExternalSchemes(String url) {
        if (url == null) return false;
        try {
            if (url.startsWith("tel:")) {
                Intent intent = new Intent(Intent.ACTION_DIAL, Uri.parse(url));
                startActivity(intent);
                return true;
            } else if (url.startsWith("mailto:")) {
                Intent intent = new Intent(Intent.ACTION_SENDTO, Uri.parse(url));
                startActivity(intent);
                return true;
            } else if (url.startsWith("sms:")) {
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                startActivity(intent);
                return true;
            } else if (url.startsWith("whatsapp://") || url.startsWith("https://wa.me/") || url.startsWith("https://api.whatsapp.com/")) {
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                startActivity(intent);
                return true;
            } else if (url.startsWith("upi://") || url.startsWith("phonepe://") || url.startsWith("paytmmp://") || url.startsWith("tez://") || url.startsWith("gpay://")) {
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                startActivity(intent);
                return true;
            } else if (url.startsWith("intent://")) {
                Intent intent = Intent.parseUri(url, Intent.URI_INTENT_SCHEME);
                if (intent != null) {
                    PackageManager pm = getPackageManager();
                    if (intent.resolveActivity(pm) != null) {
                        startActivity(intent);
                        return true;
                    }
                    String fallbackUrl = intent.getStringExtra("browser_fallback_url");
                    if (fallbackUrl != null) {
                        WebView webView = getBridge().getWebView();
                        if (webView != null) webView.loadUrl(fallbackUrl);
                        return true;
                    }
                    String appPackage = intent.getPackage();
                    if (appPackage != null) {
                        try {
                            Intent marketIntent = new Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=" + appPackage));
                            startActivity(marketIntent);
                            return true;
                        } catch (Exception ignored) {}
                    }
                }
                return true;
            }
        } catch (Exception e) {
            Toast.makeText(this, "Application not found to handle this action.", Toast.LENGTH_SHORT).show();
            return true;
        }
        return false;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, @NonNull String[] permissions, @NonNull int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }

    private class NativeDownloadBridge {
        @JavascriptInterface
        public void saveBase64File(String dataUrl, String mimeType, String fileName) {
            saveDataUrlToDownloads(dataUrl, mimeType, fileName);
        }
    }

    private void saveDataUrlToDownloads(String dataUrl, String mimeType, String rawFileName) {
        try {
            if (dataUrl == null || dataUrl.isEmpty()) return;
            String base64Payload = dataUrl.contains(",") ? dataUrl.substring(dataUrl.indexOf(",") + 1) : dataUrl;
            byte[] decoded = Base64.decode(base64Payload, Base64.DEFAULT);
            String cleanName = (rawFileName != null && !rawFileName.trim().isEmpty())
                ? rawFileName.trim().replaceAll("[^a-zA-Z0-9._-]", "_")
                : ("qarovia-" + System.currentTimeMillis() + ".bin");
            String resolvedMime = (mimeType != null && !mimeType.trim().isEmpty()) ? mimeType : "application/octet-stream";

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                ContentValues values = new ContentValues();
                values.put(MediaStore.Downloads.DISPLAY_NAME, cleanName);
                values.put(MediaStore.Downloads.MIME_TYPE, resolvedMime);
                values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
                Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                if (uri != null) {
                    try (OutputStream os = getContentResolver().openOutputStream(uri)) {
                        if (os != null) {
                            os.write(decoded);
                            os.flush();
                        }
                    }
                }
            } else {
                File dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
                if (!dir.exists()) dir.mkdirs();
                File out = new File(dir, cleanName);
                try (FileOutputStream fos = new FileOutputStream(out)) {
                    fos.write(decoded);
                    fos.flush();
                }
            }
            runOnUiThread(() -> Toast.makeText(getApplicationContext(), "Saved to Downloads: " + cleanName, Toast.LENGTH_SHORT).show());
        } catch (Exception e) {
            runOnUiThread(() -> Toast.makeText(getApplicationContext(), "Unable to save file to Downloads.", Toast.LENGTH_SHORT).show());
        }
    }

    @Override
    public void onPause() {
        CookieManager.getInstance().flush();
        super.onPause();
    }
}
