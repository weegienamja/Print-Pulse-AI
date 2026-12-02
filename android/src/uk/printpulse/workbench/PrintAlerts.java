package uk.printpulse.workbench;

import android.Manifest;
import android.app.*;
import android.app.job.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.os.Build;
import android.webkit.CookieManager;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URL;
import java.util.concurrent.FutureTask;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

public final class PrintAlerts extends JobService {
    private static final String CHANNEL="print_faults", PREFS="print_alerts";
    private static final int JOB=3064;
    private FutureTask<Void> active;

    static void channel(Context c){
        NotificationChannel alerts=new NotificationChannel(CHANNEL,"Print problems",NotificationManager.IMPORTANCE_HIGH);
        alerts.setDescription("Confirmed camera concerns from your PrintPulse workspace");
        c.getSystemService(NotificationManager.class).createNotificationChannel(alerts);
    }
    static boolean allowed(Context c){
        return (Build.VERSION.SDK_INT<33 || c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)==PackageManager.PERMISSION_GRANTED)
            && c.getSystemService(NotificationManager.class).areNotificationsEnabled()
            && c.getSystemService(NotificationManager.class).getNotificationChannel(CHANNEL).getImportance()!=NotificationManager.IMPORTANCE_NONE;
    }
    static void schedule(Context c){
        if(!c.getResources().getBoolean(R.bool.hosted))return;
        channel(c);
        JobScheduler scheduler=c.getSystemService(JobScheduler.class);
        if(allowed(c) && scheduler.getPendingJob(JOB)==null){
            scheduler.schedule(new JobInfo.Builder(JOB,new ComponentName(c,PrintAlerts.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPeriodic(15*60*1000L).setPersisted(true).build());
        }
    }
    @Override public boolean onStartJob(JobParameters params){
        channel(this);
        if(!allowed(this))return false;

        FutureTask<Void> task=new FutureTask<Void>(()->{poll(this);return null;}){
            @Override protected void done(){getMainExecutorCompat().post(()->{
                if(active==this){active=null;jobFinished(params,false);}
            });}
        };
        active=task;
        new Thread(task,"PrintPulse alerts").start();
        return true;
    }
    private android.os.Handler getMainExecutorCompat(){return new android.os.Handler(android.os.Looper.getMainLooper());}
    @Override public boolean onStopJob(JobParameters params){
        FutureTask<Void> task=active;active=null;
        if(task!=null)task.cancel(true);
        return false;
    }
    static String workspace(Context c){return c.getSharedPreferences("workspaces",MODE_PRIVATE).getString("host",c.getString(R.string.hub_host));}
    static String cookie(Context c){
        return CookieManager.getInstance().getCookie("https://"+workspace(c)+"/api/watch/alerts");
    }
    static synchronized void poll(Context c){
        String host=workspace(c);
        String base="https://"+host;
        String cookie=CookieManager.getInstance().getCookie(base+"/api/watch/alerts");
        if(cookie==null || cookie.isEmpty() || !allowed(c))return;
        SharedPreferences prefs=c.getSharedPreferences(PREFS,MODE_PRIVATE);
        String cursor="seen:"+host;
        long seen=prefs.getLong(cursor,host.equals(c.getString(R.string.hub_host))?prefs.getLong("seen",0):0);
        HttpsURLConnection conn=null;
        try{
            conn=(HttpsURLConnection)new URL(base+"/api/watch/alerts?after="+seen).openConnection();
            conn.setInstanceFollowRedirects(false);conn.setConnectTimeout(8000);conn.setReadTimeout(10000);
            conn.setRequestProperty("Cookie",cookie);
            if(conn.getResponseCode()!=200)return;
            ByteArrayOutputStream content=new ByteArrayOutputStream();
            try(InputStream in=conn.getInputStream()){
                byte[] buf=new byte[4096];int n;
                while((n=in.read(buf))!=-1){if(content.size()+n>600000)return;content.write(buf,0,n);}
            }
            JSONArray items=new JSONArray(content.toString("UTF-8"));
            for(int i=items.length()-1;i>=0;i--){
                if(Thread.currentThread().isInterrupted())return;
                JSONObject row=items.getJSONObject(i);long id=row.getLong("id");
                if(!host.equals(workspace(c)))return;
                if(id<=seen)continue;
                long at=(long)(row.getDouble("created")*1000);
                if(row.getInt("acknowledged")==0 && at>System.currentTimeMillis()-86400000L){
                    Intent open=new Intent(c,Workbench.class).putExtra("watch",row.getString("device")).putExtra("workspace",host).setData(android.net.Uri.parse(base+"/#alert/"+id))
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP|Intent.FLAG_ACTIVITY_SINGLE_TOP);
                    PendingIntent tap=PendingIntent.getActivity(c,(int)id,open,PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
                    Notification alert=new Notification.Builder(c,CHANNEL).setSmallIcon(R.drawable.workbench)
                        .setContentTitle(("printer_event".equals(row.optString("category"))?"Printer update · ":"Check ")+row.getString("name")).setContentText(row.getString("observation"))
                        .setStyle(new Notification.BigTextStyle().bigText(row.getString("observation")))
                        .setWhen(at).setShowWhen(true).setVisibility(Notification.VISIBILITY_PRIVATE)
                        .setContentIntent(tap).setAutoCancel(true).build();
                    if(!allowed(c))return;
                    c.getSystemService(NotificationManager.class).notify("print:"+host, (int)id,alert);
                }
                prefs.edit().putLong(cursor,id).apply();
            }
        }catch(Exception ignored){/* The next scheduled refresh uses the current sign-in. */}
        finally{if(conn!=null)conn.disconnect();}
    }
}
