package uk.printpulse.workbench;

import android.app.*;
import android.content.Intent;
import android.os.IBinder;
import android.webkit.CookieManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public final class LiveAlerts extends Service {
    private ScheduledExecutorService timer;
    @Override public IBinder onBind(Intent intent){return null;}
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        if(intent!=null && "stop".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        String channel="live_monitor";
        NotificationManager manager=getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(channel,"Live alert connection",NotificationManager.IMPORTANCE_LOW));
        PendingIntent stop=PendingIntent.getService(this,0,new Intent(this,LiveAlerts.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
        PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,Workbench.class),PendingIntent.FLAG_IMMUTABLE);
        startForeground(6401,new Notification.Builder(this,channel).setSmallIcon(R.drawable.workbench)
            .setContentTitle("PrintPulse live alerts").setContentText("Listening for confirmed print problems")
            .setContentIntent(open).setOngoing(true).addAction(new Notification.Action.Builder(null,"Stop",stop).build()).build());
        if(!getResources().getBoolean(R.bool.hosted) || !PrintAlerts.allowed(this)){stopSelf();return START_NOT_STICKY;}
        CookieManager.getInstance();
        if(timer==null){
            timer=Executors.newSingleThreadScheduledExecutor();
            timer.scheduleWithFixedDelay(()->{
                if(!PrintAlerts.allowed(this)){stopSelf();return;}
                String cookie=PrintAlerts.cookie(this);
                if(cookie==null || cookie.isEmpty()){stopSelf();return;}
                PrintAlerts.poll(this,cookie);
            },0,15,TimeUnit.SECONDS);
        }
        return START_NOT_STICKY;
    }
    @Override public void onDestroy(){
        if(timer!=null)timer.shutdownNow();
        stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
}
