package app.tangosergeant;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.location.LocationManager;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.wifi.SoftApConfiguration;
import android.net.wifi.WifiConfiguration;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.WindowManager;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.Collections;

/**
 * What the WebView does not give (SPEC section 11, "The Android app"), for app/native.js:
 * the screen kept on, and for the length of a run a media session (headset: one press
 * "toggle", a double press "what"), audio focus (a call or another player: "interrupt"), the
 * headset unplugged ("interrupt"), and a media-playback foreground service so the run plays on
 * with the screen off.
 *
 * <p>For two phones in sync (SPEC 11, P18 stage A): the clock exchange at a native socket
 * (ClockLink), the monotonic clock for the page to tie performance.now() to, the output the
 * sound goes to, the phone's addresses, and a local-only hotspot. The hotspot needs "nearby
 * devices" on Android 13 and later, "location" with Location on before; it reads no location.
 */
@CapacitorPlugin(
    name = "TangoNative",
    permissions = {
        @Permission(alias = "nearby", strings = { "android.permission.NEARBY_WIFI_DEVICES" }),
        @Permission(
            alias = "location",
            strings = { "android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION" }
        ),
    }
)
public class TangoNativePlugin extends Plugin {

    private MediaSession session;
    private AudioFocusRequest focus;
    private BroadcastReceiver noisy;
    private WifiManager.LocalOnlyHotspotReservation hotspot;

    // ---------- two phones in sync (P18 stage A) ----------

    /** {host, port, key, count?, gapMs?, timeoutMs?}: the round trips, see ClockLink.exchange. */
    @PluginMethod
    public void clockExchange(PluginCall call) {
        String host = call.getString("host");
        Integer port = call.getInt("port");
        String key = call.getString("key");
        if (host == null || port == null || key == null) {
            call.reject("host, port and key are needed");
            return;
        }
        int count = call.getInt("count", 40);
        int gap = call.getInt("gapMs", 25);
        int timeout = call.getInt("timeoutMs", 500);
        new Thread(
            () -> {
                try {
                    call.resolve(new JSObject(ClockLink.exchange(host, port, key, count, gap, timeout).toString()));
                } catch (Exception e) {
                    call.reject(e.getMessage() != null ? e.getMessage() : e.toString());
                }
            },
            "clock-exchange"
        )
            .start();
    }

    /** {us}: the monotonic clock the exchange stamps with, for a bracketed call from the page. */
    @PluginMethod
    public void now(PluginCall call) {
        JSObject r = new JSObject();
        r.put("us", ClockLink.nowMicros());
        call.resolve(r);
    }

    /** {id, kind, name}: where media sound goes now (Bluetooth, a wire or USB, or the speaker). */
    @PluginMethod
    public void audioOutput(PluginCall call) {
        AudioManager audio = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
        AudioDeviceInfo best = null;
        int bestRank = -1;
        for (AudioDeviceInfo d : audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
            int rank = outputRank(d.getType());
            if (rank > bestRank) {
                best = d;
                bestRank = rank;
            }
        }
        String kind = bestRank >= 3 ? "bluetooth" : bestRank == 2 ? "wired" : "speaker";
        String name = best != null && best.getProductName() != null ? best.getProductName().toString() : "";
        if (kind.equals("speaker")) name = "Phone speaker";
        JSObject r = new JSObject();
        r.put("kind", kind);
        r.put("name", name);
        r.put("id", kind + ":" + name);
        call.resolve(r);
    }

    private static int outputRank(int type) {
        if (type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP) return 4;
        if (Build.VERSION.SDK_INT >= 31 && (type == AudioDeviceInfo.TYPE_BLE_HEADSET || type == AudioDeviceInfo.TYPE_BLE_SPEAKER)) {
            return 3;
        }
        if (
            type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
            type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
            type == AudioDeviceInfo.TYPE_USB_HEADSET
        ) {
            return 2;
        }
        if (type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) return 1;
        return 0;
    }

    /** {addresses, sdk}: this phone's IPv4 addresses and Android version, for the Sync lab. */
    @PluginMethod
    public void addresses(PluginCall call) {
        JSArray list = new JSArray();
        try {
            for (NetworkInterface nif : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!nif.isUp() || nif.isLoopback()) continue;
                for (InetAddress a : Collections.list(nif.getInetAddresses())) {
                    if (a instanceof Inet4Address) list.put(nif.getName() + " " + a.getHostAddress());
                }
            }
        } catch (Exception e) {
            Log.w("TangoSergeant", "addresses", e);
        }
        JSObject r = new JSObject();
        r.put("addresses", list);
        r.put("sdk", Build.VERSION.SDK_INT);
        call.resolve(r);
    }

    private String hotspotAlias() {
        return Build.VERSION.SDK_INT >= 33 ? "nearby" : "location";
    }

    /** Open a local-only hotspot (no internet behind it): {ssid, password}. */
    @PluginMethod
    public void startHotspot(PluginCall call) {
        if (getPermissionState(hotspotAlias()) != PermissionState.GRANTED) {
            requestPermissionForAlias(hotspotAlias(), call, "hotspotPermission");
            return;
        }
        openHotspot(call);
    }

    @PermissionCallback
    private void hotspotPermission(PluginCall call) {
        if (getPermissionState(hotspotAlias()) == PermissionState.GRANTED) openHotspot(call);
        else call.reject("The permission was not given.", "denied");
    }

    private void openHotspot(PluginCall call) {
        Context context = getContext();
        if (Build.VERSION.SDK_INT < 33 && Build.VERSION.SDK_INT >= 28) {
            LocationManager location = (LocationManager) context.getSystemService(Context.LOCATION_SERVICE);
            if (location != null && !location.isLocationEnabled()) {
                call.reject("Location is switched off.", "location-off");
                return;
            }
        }
        if (hotspot != null) {
            resolveHotspot(call, hotspot);
            return;
        }
        WifiManager wifi = (WifiManager) context.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        try {
            wifi.startLocalOnlyHotspot(
                new WifiManager.LocalOnlyHotspotCallback() {
                    @Override
                    public void onStarted(WifiManager.LocalOnlyHotspotReservation reservation) {
                        hotspot = reservation;
                        resolveHotspot(call, reservation);
                    }

                    @Override
                    public void onStopped() {
                        hotspot = null;
                        emit("hotspot", "stopped");
                    }

                    @Override
                    public void onFailed(int reason) {
                        call.reject("The hotspot did not start (reason " + reason + ").", "failed-" + reason);
                    }
                },
                new Handler(Looper.getMainLooper())
            );
        } catch (RuntimeException e) {
            call.reject(e.toString(), "failed");
        }
    }

    @SuppressWarnings("deprecation")
    private void resolveHotspot(PluginCall call, WifiManager.LocalOnlyHotspotReservation reservation) {
        String ssid = null;
        String password = null;
        if (Build.VERSION.SDK_INT >= 30) {
            SoftApConfiguration c = reservation.getSoftApConfiguration();
            ssid = c.getSsid();
            password = c.getPassphrase();
        } else {
            WifiConfiguration c = reservation.getWifiConfiguration();
            if (c != null) {
                ssid = c.SSID;
                password = c.preSharedKey;
            }
        }
        JSObject r = new JSObject();
        r.put("ssid", ssid);
        r.put("password", password);
        call.resolve(r);
    }

    @PluginMethod
    public void stopHotspot(PluginCall call) {
        closeHotspot();
        call.resolve();
    }

    private void closeHotspot() {
        if (hotspot != null) {
            hotspot.close();
            hotspot = null;
        }
    }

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
        closeHotspot(); // SPEC 11: the hotspot is closed when the session ends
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
