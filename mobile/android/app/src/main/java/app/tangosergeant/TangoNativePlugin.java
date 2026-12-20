package app.tangosergeant;

import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.location.LocationManager;
import android.media.AudioAttributes;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.Uri;
import android.net.wifi.SoftApConfiguration;
import android.net.wifi.WifiConfiguration;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiNetworkSpecifier;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.Settings;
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
 * <p>For two phones in sync (SPEC 11, P18): the clock exchange at a native socket (ClockLink),
 * the pair link's socket (PairLink), the monotonic clock for the page to tie performance.now()
 * to, the output the sound goes to and its changes in a run, the phone's addresses, a local-only
 * hotspot, and joining the partner's hotspot through Android's dialog. The hotspot needs "nearby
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
        Network network = joined;
        new Thread(
            () -> {
                try {
                    call.resolve(
                        new JSObject(ClockLink.exchange(host, port, key, count, gap, timeout, network).toString())
                    );
                } catch (Exception e) {
                    call.reject(e.getMessage() != null ? e.getMessage() : e.toString());
                }
            },
            "clock-exchange"
        )
            .start();
    }

    // ---------- the pair link (P18 stage B) ----------

    private PairLink pair;
    private Network joined; // the app hotspot of the partner, joined by joinWifi
    private ConnectivityManager.NetworkCallback joining;

    private void closePair() {
        if (pair != null) {
            pair.close();
            pair = null;
        }
    }

    /** {port, key}: listen for the partner's phone (the host). Resolves {port}. */
    @PluginMethod
    public void pairListen(PluginCall call) {
        String key = call.getString("key");
        if (key == null) {
            call.reject("key is needed");
            return;
        }
        closePair();
        try {
            pair = PairLink.listen(call.getInt("port", 47100), key, this::pairPacket);
        } catch (Exception e) {
            try {
                pair = PairLink.listen(0, key, this::pairPacket); // the port is taken: any other
            } catch (Exception e2) {
                call.reject(e2.toString());
                return;
            }
        }
        JSObject r = new JSObject();
        r.put("port", pair.port());
        call.resolve(r);
    }

    /** {host, port, key}: dial the host's phone (the joiner). */
    @PluginMethod
    public void pairDial(PluginCall call) {
        String host = call.getString("host");
        Integer port = call.getInt("port");
        String key = call.getString("key");
        if (host == null || port == null || key == null) {
            call.reject("host, port and key are needed");
            return;
        }
        closePair();
        Network network = joined;
        new Thread(
            () -> {
                try {
                    pair = PairLink.dial(host, port, key, network, this::pairPacket);
                    call.resolve();
                } catch (Exception e) {
                    call.reject(e.toString());
                }
            },
            "pair-dial"
        )
            .start();
    }

    private void pairPacket(String json) {
        JSObject data = new JSObject();
        data.put("json", json);
        notifyListeners("pairPacket", data);
    }

    /** {json}: one packet to the partner, sealed here. */
    @PluginMethod
    public void pairSend(PluginCall call) {
        PairLink link = pair;
        String json = call.getString("json");
        if (link == null || json == null) {
            call.resolve();
            return;
        }
        new Thread(
            () -> {
                try {
                    link.send(json);
                } catch (Exception e) {
                    Log.w("TangoSergeant", "pair send", e);
                }
                call.resolve();
            },
            "pair-send"
        )
            .start();
    }

    @PluginMethod
    public void pairClose(PluginCall call) {
        closePair();
        call.resolve();
    }

    /**
     * {ssid, password}: join the partner's app hotspot through Android's own dialog (SPEC 11,
     * "Pairing", way 2; Android 10 or later). It has no internet: the phone keeps its own, and
     * only the pair link's sockets are bound to it. Resolves when joined.
     */
    @PluginMethod
    public void joinWifi(PluginCall call) {
        String ssid = call.getString("ssid");
        String password = call.getString("password");
        if (ssid == null) {
            call.reject("ssid is needed");
            return;
        }
        if (Build.VERSION.SDK_INT < 29) {
            call.reject("Android 10 or later is needed to join from the app.", "old");
            return;
        }
        leaveWifi();
        WifiNetworkSpecifier.Builder spec = new WifiNetworkSpecifier.Builder().setSsid(ssid);
        if (password != null && !password.isEmpty()) spec.setWpa2Passphrase(password);
        NetworkRequest request = new NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .setNetworkSpecifier(spec.build())
            .build();
        ConnectivityManager cm = (ConnectivityManager) getContext().getSystemService(Context.CONNECTIVITY_SERVICE);
        final boolean[] answered = { false };
        joining = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                joined = network;
                if (!answered[0]) {
                    answered[0] = true;
                    call.resolve();
                }
            }

            @Override
            public void onUnavailable() {
                if (!answered[0]) {
                    answered[0] = true;
                    call.reject("The phone did not join the Wi-Fi.", "unavailable");
                }
            }

            @Override
            public void onLost(Network network) {
                if (network.equals(joined)) joined = null;
            }
        };
        try {
            cm.requestNetwork(request, joining);
        } catch (RuntimeException e) {
            joining = null;
            call.reject(e.toString(), "failed");
        }
    }

    @PluginMethod
    public void leaveWifi(PluginCall call) {
        leaveWifi();
        call.resolve();
    }

    private void leaveWifi() {
        if (joining != null) {
            ConnectivityManager cm = (ConnectivityManager) getContext().getSystemService(Context.CONNECTIVITY_SERVICE);
            try {
                cm.unregisterNetworkCallback(joining);
            } catch (RuntimeException ignored) {}
            joining = null;
        }
        joined = null;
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
        call.resolve(currentOutput());
    }

    private JSObject currentOutput() {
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
        return r;
    }

    // The output changing in a run (an earpiece set disconnects, a wire is plugged in): SPEC 11,
    // "The output changes": that phone pauses, so both do.
    private AudioDeviceCallback outputs;
    private String runOutput;

    private void watchOutput() {
        AudioManager audio = (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
        runOutput = currentOutput().getString("id");
        outputs = new AudioDeviceCallback() {
            private void changed() {
                JSObject now = currentOutput();
                String id = now.getString("id");
                if (id != null && !id.equals(runOutput)) {
                    runOutput = id;
                    notifyListeners("output", now);
                    emit("interrupt", "output");
                }
            }

            @Override
            public void onAudioDevicesAdded(AudioDeviceInfo[] added) {
                changed();
            }

            @Override
            public void onAudioDevicesRemoved(AudioDeviceInfo[] removed) {
                changed();
            }
        };
        audio.registerAudioDeviceCallback(outputs, new Handler(Looper.getMainLooper()));
    }

    private void unwatchOutput() {
        if (outputs != null) {
            ((AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE)).unregisterAudioDeviceCallback(outputs);
            outputs = null;
        }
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
        if (getPermissionState(hotspotAlias()) == PermissionState.GRANTED) {
            openHotspot(call);
            return;
        }
        // Android shows its dialog no more once refused for good: then only the app's settings page.
        String permission = Build.VERSION.SDK_INT >= 33 ? "android.permission.NEARBY_WIFI_DEVICES" : "android.permission.ACCESS_FINE_LOCATION";
        boolean asks = getActivity() != null && getActivity().shouldShowRequestPermissionRationale(permission);
        call.reject("The permission was not given.", asks ? "denied" : "denied-always");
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

    // ---------- pairing guides the user (SPEC 11) ----------

    /** Start `intent` from the app; false when the phone has no page for it. */
    private boolean launch(Intent intent) {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            getContext().startActivity(intent);
            return true;
        } catch (ActivityNotFoundException | SecurityException e) {
            Log.w("TangoSergeant", "no page for " + intent, e);
            return false;
        }
    }

    /**
     * {which: "wifi" | "hotspot" | "location" | "app"}: opens Android's page, resolves {opened}.
     * The hotspot has no public page: Android's tether settings by action, then by component, then
     * the network settings ("network"), which every phone has.
     */
    @PluginMethod
    public void openSettings(PluginCall call) {
        String which = call.getString("which", "");
        String opened = which;
        boolean ok;
        switch (which) {
            case "wifi":
                ok = launch(new Intent(Settings.ACTION_WIFI_SETTINGS));
                break;
            case "location":
                ok = launch(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));
                break;
            case "app":
                ok = launch(
                    new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getContext().getPackageName(), null))
                );
                break;
            case "hotspot":
                ok =
                    launch(new Intent("android.settings.TETHER_SETTINGS")) ||
                    launch(new Intent().setComponent(new ComponentName("com.android.settings", "com.android.settings.TetherSettings")));
                if (!ok) {
                    opened = "network";
                    ok = launch(new Intent(Settings.ACTION_WIRELESS_SETTINGS)) || launch(new Intent(Settings.ACTION_SETTINGS));
                }
                break;
            default:
                call.reject("which is one of wifi, hotspot, location, app");
                return;
        }
        if (!ok) {
            call.reject("The phone has no such page.", "none");
            return;
        }
        JSObject r = new JSObject();
        r.put("opened", opened);
        call.resolve(r);
    }

    /** Opens the phone's camera app; its QR reader opens the partner's tangosergeant: link here. */
    @PluginMethod
    public void openCamera(PluginCall call) {
        if (launch(new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA))) call.resolve();
        else call.reject("The phone has no camera app.", "none");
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
        watchOutput();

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
        closePair();
        leaveWifi();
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
        unwatchOutput();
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
