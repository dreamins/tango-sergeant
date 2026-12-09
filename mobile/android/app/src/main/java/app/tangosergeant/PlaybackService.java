package app.tangosergeant;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;
import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;

/**
 * A media-playback foreground service for the length of a run, so that Android neither
 * suspends the WebView nor kills the app while the drill plays with the screen off (SPEC 11).
 * Its notification shows the drill; tapping it brings the app back.
 *
 * Android closes the app if a service started with startForegroundService is stopped before
 * it calls startForeground. So the plugin never stops one on its way: it clears `wanted`, and
 * the service, once in the foreground, stops itself.
 */
public class PlaybackService extends Service {

    private static final String CHANNEL = "run";
    private static final int ID = 1;

    /** Whether a run wants the service; read when a start arrives. */
    static volatile boolean wanted = false;
    /** Whether the service is in the foreground now. */
    static volatile boolean running = false;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel channel = new NotificationChannel(CHANNEL, "Drill playing", NotificationManager.IMPORTANCE_LOW);
            channel.setShowBadge(false);
            manager.createNotificationChannel(channel);
        }
        String title = intent != null ? intent.getStringExtra("title") : null;
        PendingIntent open = PendingIntent.getActivity(
            this,
            0,
            new Intent(this, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE
        );
        Notification notification = new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_run) // one colour, as a status-bar icon must be
            .setContentTitle(title != null ? title : "Tango Sergeant")
            .setContentText("Drill playing")
            .setContentIntent(open)
            .setOngoing(true)
            .setSilent(true)
            .build();
        int type = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK : 0;
        try {
            ServiceCompat.startForeground(this, ID, notification, type);
            running = true;
        } catch (RuntimeException e) {
            // Refused (the app already in the background): the run plays on while the screen is on.
            Log.w("TangoSergeant", "playback service not in the foreground", e);
            running = false;
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!wanted) {
            // The run ended before this start arrived.
            running = false;
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE);
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
