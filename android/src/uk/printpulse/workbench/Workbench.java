package uk.printpulse.workbench;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.ContentResolver;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.*;
import android.view.View;
import android.view.WindowInsets;
import android.widget.*;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;

public final class Workbench extends Activity {
    private WebView web;
    private LinearLayout root, offline;
    private String host, exportUrl;
    private TextView caption;
    private static final int SAVE = 271, PICK = 272;
    private ValueCallback<Uri[]> pendingFile;
    private int dp(int n){return Math.round(getResources().getDisplayMetrics().density*n);}
    private boolean hosted(){return getResources().getBoolean(R.bool.hosted);}
    private String origin(){return "https://"+host+(hosted()?"":":8787");}
    private boolean trusted(Uri uri){
        return "https".equals(uri.getScheme()) && host.equals(uri.getHost()) && (hosted()?(uri.getPort()==-1 || uri.getPort()==443):uri.getPort()==8787) && uri.getUserInfo()==null;
    }
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        host=hosted()?PrintAlerts.workspace(this):getPreferences(0).getString("hub",getString(R.string.hub_host));
        root=new LinearLayout(this);root.setOrientation(LinearLayout.VERTICAL);root.setBackgroundColor(Color.rgb(237,243,247));
        root.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
        setContentView(root);
        getWindow().setStatusBarColor(Color.WHITE);getWindow().setNavigationBarColor(Color.WHITE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR|View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        LinearLayout bar=new LinearLayout(this);bar.setGravity(android.view.Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(14),0,dp(6),0);root.addView(bar,-1,dp(42));
        caption=new TextView(this);caption.setTextSize(12);caption.setTextColor(Color.rgb(49,84,101));
        bar.addView(caption,new LinearLayout.LayoutParams(0,-2,1));Button hub=new Button(this,null,android.R.attr.borderlessButtonStyle);
        hub.setText(hosted()?"Server":"Hub settings");hub.setAllCaps(false);hub.setTextSize(12);bar.addView(hub);hub.setOnClickListener(v->settings());
        if(hosted()){
            PrintAlerts.schedule(this);
            Button alerts=new Button(this,null,android.R.attr.borderlessButtonStyle);
            alerts.setText("Alerts");alerts.setAllCaps(false);bar.addView(alerts);
            alerts.setOnClickListener(v->{
                if(android.os.Build.VERSION.SDK_INT>=33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED
                    && (!getPreferences(0).getBoolean("askedAlerts",false) || shouldShowRequestPermissionRationale(android.Manifest.permission.POST_NOTIFICATIONS))){
                    getPreferences(0).edit().putBoolean("askedAlerts",true).apply();
                    requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},273);
                }else if(PrintAlerts.allowed(this)){
                    alertOptions();
                }else{
                    startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE,getPackageName()));
                }
            });
        }
        offline=new LinearLayout(this);offline.setOrientation(LinearLayout.VERTICAL);offline.setPadding(dp(22),dp(35),dp(22),dp(12));root.addView(offline);
        TextView copy=new TextView(this);copy.setText(hosted()?"Workspace unavailable\n\nCheck your mobile data or Wi-Fi connection, then tap Reconnect.":"PC hub unavailable\n\nKeep PrintPulse open on the PC and connect your phone to the same home network. Check the hub address if it has changed.");
        copy.setTextSize(17);offline.addView(copy);Button retry=new Button(this);retry.setText("Reconnect");offline.addView(retry);retry.setOnClickListener(v->connect());
        web=new WebView(this);root.addView(web,new LinearLayout.LayoutParams(-1,0,1));
        WebSettings opt=web.getSettings();opt.setJavaScriptEnabled(true);opt.setDomStorageEnabled(true);
        opt.setAllowFileAccess(false);opt.setAllowContentAccess(false);opt.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        opt.setMediaPlaybackRequiresUserGesture(false);
        opt.setCacheMode(WebSettings.LOAD_NO_CACHE);CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
        web.setWebChromeClient(new WebChromeClient(){
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params){
                if(view.getUrl()==null || !trusted(Uri.parse(view.getUrl())))return false;
                if(pendingFile!=null)pendingFile.onReceiveValue(null);
                pendingFile=callback;
                try {
                    startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), PICK);
                } catch(android.content.ActivityNotFoundException e) {
                    pendingFile=null;callback.onReceiveValue(null);message("No document picker available.");
                }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri uri = r.getUrl();
                if (trusted(uri)) return false;
                String site = uri.getHost();
                boolean guide = "wiki.anycubic.com".equals(site) || "docs.hetzner.com".equals(site) || "www.klipper3d.org".equals(site);
                if (guide && "https".equals(uri.getScheme()) && uri.getUserInfo() == null
                        && uri.getPort() == -1 && r.isForMainFrame() && r.hasGesture()) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
                    catch (android.content.ActivityNotFoundException ignored) { message("No browser available."); }
                }
                return true;
            }
            @Override public void onReceivedError(WebView v,WebResourceRequest r,WebResourceError e){if(r.isForMainFrame())unavailable();}
            @Override public void onReceivedSslError(WebView v,SslErrorHandler handler,android.net.http.SslError err){
                handler.cancel();unavailable();caption.setText("Hub certificate could not be verified");
            }
            @Override public void onPageFinished(WebView v,String url){
                CookieManager.getInstance().flush();
            }
        });
        web.setDownloadListener((url,agent,disp,mime,size)->{
            Uri uri=Uri.parse(url); if(!trusted(uri) || uri.getPath()==null || !uri.getPath().startsWith("/api/"))return;
            String filename="PrintPulse.apk";
            if(uri.getPath().endsWith("/export"))filename="PrintPulse-readings."+("json".equals(uri.getQueryParameter("format"))?"json":"csv");
            if(uri.getPath().startsWith("/api/library/files/") && uri.getPath().contains("/download/")){
                String name=uri.getLastPathSegment();
                if(name!=null && !name.contains("/") && name.indexOf(92)<0 && name.length()<=180)filename=name;
            }
            exportUrl=url;
            Intent intent=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(mime==null?"application/octet-stream":mime).putExtra(Intent.EXTRA_TITLE,filename);
            startActivityForResult(intent,SAVE);
        });
        if(state!=null)exportUrl=state.getString("export");
        connect();
    }
    private void connect(){offline.setVisibility(View.GONE);web.setVisibility(View.VISIBLE);caption.setText((hosted()?"Workspace  ·  ":"Home hub  ·  ")+host);web.loadUrl(startUrl());}
    private void alertOptions(){
        new AlertDialog.Builder(this).setTitle("Print alerts")
            .setMessage("Live alerts check your signed-in workspace every 15 seconds, including while the app is closed. This uses mobile data and battery. Standard alerts refresh when Android schedules them.")
            .setPositiveButton("Start live alerts",(d,w)->startForegroundService(new Intent(this,LiveAlerts.class)))
            .setNeutralButton("Standard only",(d,w)->{stopService(new Intent(this,LiveAlerts.class));PrintAlerts.schedule(this);})
            .setNegativeButton("Close",null).show();
    }
    private String startUrl(){
        String device=getIntent().getStringExtra("watch");
        String alertHost=getIntent().getStringExtra("workspace");
        return origin()+"/"+(hosted() && (alertHost==null || host.equals(alertHost)) && device!=null && device.matches("[a-zA-Z0-9-]{1,64}")?"#watch/"+device:"");
    }
    @Override protected void onNewIntent(Intent intent){super.onNewIntent(intent);setIntent(intent);if(intent.hasExtra("watch"))web.loadUrl(startUrl());}
    @Override protected void onResume(){super.onResume();if(hosted())PrintAlerts.schedule(this);}
    @Override public void onRequestPermissionsResult(int request,String[] permissions,int[] grants){
        super.onRequestPermissionsResult(request,permissions,grants);
        if(request==273){PrintAlerts.schedule(this);if(PrintAlerts.allowed(this))alertOptions();else message("You can enable notifications under Alerts.");}
    }
    private void unavailable(){web.setVisibility(View.GONE);offline.setVisibility(View.VISIBLE);caption.setText("Offline  ·  "+host);}
    private static boolean privateIPv4(String value){
        String[] parts=value.split("\\.",-1);if(parts.length!=4)return false;
        int[] a=new int[4];for(int i=0;i<4;i++){if(!parts[i].matches("0|[1-9][0-9]{0,2}"))return false;a[i]=Integer.parseInt(parts[i]);if(a[i]>255)return false;}
        return a[0]==10 || (a[0]==172 && a[1]>=16 && a[1]<=31) || (a[0]==192 && a[1]==168);
    }
    private void settings(){
        EditText field=new EditText(this);field.setText(host);field.setSelectAllOnFocus(true);field.setSingleLine(true);
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle(hosted()?"Workspace server":"Home hub address").setMessage(hosted()?"Enter the HTTPS hostname for your PrintPulse workspace.":"Use the PC address shown in PrintPulse Account.")
            .setView(field).setNegativeButton("Cancel",null).setPositiveButton("Connect",null).create();
        dialog.setOnShowListener(e->dialog.getButton(-1).setOnClickListener(v->{
            String next=field.getText().toString().trim();
            if(hosted()){
                next=next.toLowerCase(java.util.Locale.ROOT);
                if(next.startsWith("https://"))next=next.substring(8);
                if(next.endsWith("/"))next=next.substring(0,next.length()-1);
                if(next.length()>253 || !next.matches("(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}")){
                    field.setError("Enter a DNS hostname with a valid HTTPS certificate");return;
                }
                if(!host.equals(next)){
                    stopService(new Intent(this,LiveAlerts.class));
                    getSharedPreferences("workspaces",MODE_PRIVATE).edit().putString("host",next).commit();
                    host=next;exportUrl=null;web.stopLoading();web.clearHistory();getIntent().removeExtra("watch");
                    recreate();dialog.dismiss();return;
                }
            } else if(!privateIPv4(next)){field.setError("Enter a private IPv4 address");return;}
            host=next;getPreferences(0).edit().putString("hub",host).apply();dialog.dismiss();connect();
        }));dialog.show();
    }
    @Override protected void onActivityResult(int req,int result,Intent data){
        super.onActivityResult(req,result,data);
        if(req==PICK){
            Uri selected=result==RESULT_OK && data!=null ? data.getData() : null;
            if(pendingFile!=null){
                boolean allowed=selected!=null && "content".equals(selected.getScheme())
                    && !getPackageName().equals(selected.getAuthority()) && web.getUrl()!=null && trusted(Uri.parse(web.getUrl()));
                pendingFile.onReceiveValue(allowed ? new Uri[]{selected} : null);
                pendingFile=null;
            }
            return;
        }
        if(req!=SAVE || result!=RESULT_OK || data==null || data.getData()==null || exportUrl==null)return;
        String url=exportUrl; exportUrl=null;if(!trusted(Uri.parse(url)))return;
        Uri dest=data.getData();String cookie=CookieManager.getInstance().getCookie(url);ContentResolver resolver=getContentResolver();
        new Thread(()->{
            HttpsURLConnection conn=null;
            try{
                conn=(HttpsURLConnection)new URL(url).openConnection();conn.setInstanceFollowRedirects(false);
                conn.setConnectTimeout(8000);conn.setReadTimeout(30000);if(cookie!=null)conn.setRequestProperty("Cookie",cookie);
                if(conn.getResponseCode()!=200)throw new java.io.IOException();
                try(InputStream in=conn.getInputStream();OutputStream out=resolver.openOutputStream(dest,"wt")){
                    if(out==null)throw new java.io.IOException();
                    byte[] block=new byte[16384];int count;
                    while((count=in.read(block))!=-1)out.write(block,0,count);
                }message("Saved.");
            }catch(Exception e){message("Download failed. Reconnect and try again.");}
            finally{if(conn!=null)conn.disconnect();}
        }).start();
    }
    private void message(String s){runOnUiThread(()->Toast.makeText(this,s,Toast.LENGTH_LONG).show());}
    @Override protected void onSaveInstanceState(Bundle state){super.onSaveInstanceState(state);state.putString("export",exportUrl);}
    @Override protected void onPause(){CookieManager.getInstance().flush();super.onPause();}
    @Override public void onBackPressed(){if(web.canGoBack())web.goBack();else super.onBackPressed();}
    @Override protected void onDestroy(){if(pendingFile!=null){pendingFile.onReceiveValue(null);pendingFile=null;}root.removeView(web);web.destroy();super.onDestroy();}
}
