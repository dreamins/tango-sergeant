package app.tangosergeant;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.util.Log;
import android.view.WindowManager;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * What the WebView does not give (SPEC section 11, "The Android app"), for app/native.js:
 * the screen kept on, and for the length of a run a media session (headset: one press
 * "toggle", a double press "what"), audio focus (a call or another player: "interrupt"), the
 * headset unplugged ("interrupt"), and a media-playback foreground service so the run plays on
 * with the screen off.
 */
@CapacitorPlugin(name = "TangoNative")
public class TangoNativePlugin extends Plugin {

    private MediaSession session;
    private AudioFocusRequest focus;
    private BroadcastReceiver noisy;

    @PluginMethod
    public void keepScreenOn(PluginCall call) {
        boolean on = call.getBoolean("on", false);
        getActivity()
            .runOnUiThread(() -> {
                if (on) getActivity().getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                else getActivity().getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                call.resolve();
            });
    }

    /**
     * How the app ended last time, if it crashed or lost its page (MainActivity keeps it), once:
     * {text} or {} when it ended normally.
     */
    @PluginMethod
    public void lastExit(PluginCall call) {
        Context context = getContext();
        SharedPreferences prefs = context.getSharedPreferences(MainActivity.PREFS, Context.MODE_PRIVATE);
        String text = prefs.getString(MainActivity.LAST_EXIT, null);
        prefs.edit().remove(MainActivity.LAST_EXIT).apply();
        JSObject result = new JSObject();
        if (text != null) result.put("text", text);
        call.resolve(result);
    }

    @PluginMethod
    public void startRun(PluginCall call) {
        String title = call.getString("title", "Drill");
        Context context = getContext();
        releaseSession(); // a run before this one; its playback service stays

        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        AudioAttributes attributes = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
            .build();
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(attributes)
            .setWillPauseWhenDucked(false)
            .setOnAudioFocusChangeListener(change -> {
                // A short "may duck" loss (a notification sound) changes nothing; any other loss
                // pauses the run as one headset press does, and it never resumes by itself.
                if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
                    emit("interrupt", "focus");
                }
            })
            .build();
        audio.requestAudioFocus(focus);

        session = new MediaSession(context, "TangoSergeant");
        session.setCallback(
            new MediaSession.Callback() {
                // The framework turns a headset button's double press into "skip to next".
                @Override
                public void onPlay() {
                    emit("toggle", "play");
                }

                @Override
                public void onPause() {
                    emit("toggle", "pause");
                }

                @Override
                public void onSkipToNext() {
                    emit("what", "next");
                }
            }
        );
        session.setPlaybackState(
            new PlaybackState.Builder()
                .setActions(
                    PlaybackState.ACTION_PLAY |
                    PlaybackState.ACTION_PAUSE |
                    PlaybackState.ACTION_PLAY_PAUSE |
                    PlaybackState.ACTION_SKIP_TO_NEXT
                )
                .setState(PlaybackState.STATE_PLAYING, 0, 1f)
                .build()
        );
        session.setActive(true);

        noisy = new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent intent) {
                emit("interrupt", "unplugged");
            }
        };
        ContextCompat.registerReceiver(
            context,
            noisy,
            new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY),
            ContextCompat.RECEIVER_NOT_EXPORTED
        );

        PlaybackService.wanted = true;
        if (!PlaybackService.running) {
            Intent service = new Intent(context, PlaybackService.class).putExtra("title", title);
            try {
                ContextCompat.startForegroundService(context, service);
            } catch (RuntimeException e) {
                // Not allowed from the background (a headset press with the screen off): the run
                // plays on without it rather than the app closing.
                Log.w("TangoSergeant", "playback service not started", e);
            }
        }
        call.resolve();
    }

    @PluginMethod
    public void endRun(PluginCall call) {
        endRunQuietly();
        call.resolve();
    }

    @Override
    protected void handleOnDestroy() {
        endRunQuietly();
    }

    private void endRunQuietly() {
        releaseSession();
        Context context = getContext();
        PlaybackService.wanted = false;
        // A service still on its way stops itself once in the foreground (see PlaybackService).
        if (PlaybackService.running) {
            PlaybackService.running = false;
            context.stopService(new Intent(context, PlaybackService.class));
        }
    }

    /** The media session, audio focus and headset receiver of a run. */
    private void releaseSession() {
        Context context = getContext();
        if (session != null) {
            session.setActive(false);
            session.release();
            session = null;
        }
        if (focus != null) {
            ((AudioManager) context.getSystemService(Context.AUDIO_SERVICE)).abandonAudioFocusRequest(focus);
            focus = null;
        }
        if (noisy != null) {
            try {
                context.unregisterReceiver(noisy);
            } catch (IllegalArgumentException ignored) {} // already gone
            noisy = null;
        }
    }

    private void emit(String event, String why) {
        JSObject data = new JSObject();
        data.put("why", why);
        notifyListeners(event, data);
    }
}
