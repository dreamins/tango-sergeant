package app.tangosergeant;

import android.os.SystemClock;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The clock exchange of two phones in sync (SPEC section 11, "Clock"; P18 item 3a), over UDP,
 * with time stamps taken here at the socket on the monotonic clock (elapsedRealtime, in
 * microseconds), not in the page.
 *
 * <p>A packet is 64 hex digits of HMAC-SHA256 under the session key over the JSON that follows
 * them; a packet whose code does not match is dropped. The same format is spoken by
 * `tango sync peer` (src/tango_sergeant/sync.py) and app/clocklink.js.
 *
 * <p>Each request carries t1 and, as "prev", the exchange before it with all four stamps, so
 * the other end can print what this end measured; a last "report" packet carries the final one.
 */
final class ClockLink {

    private ClockLink() {}

    static long nowMicros() {
        return SystemClock.elapsedRealtimeNanos() / 1000L;
    }

    static String mac(byte[] key, byte[] body) throws Exception {
        Mac m = Mac.getInstance("HmacSHA256");
        m.init(new SecretKeySpec(key, "HmacSHA256"));
        byte[] digest = m.doFinal(body);
        char[] hex = new char[digest.length * 2];
        for (int i = 0; i < digest.length; i++) {
            hex[2 * i] = Character.forDigit((digest[i] >> 4) & 0xf, 16);
            hex[2 * i + 1] = Character.forDigit(digest[i] & 0xf, 16);
        }
        return new String(hex);
    }

    static byte[] seal(byte[] key, String json) throws Exception {
        byte[] body = json.getBytes(StandardCharsets.UTF_8);
        return (mac(key, body) + json).getBytes(StandardCharsets.UTF_8);
    }

    /** The JSON of a packet whose code matches, or null. */
    static JSONObject open(byte[] key, byte[] data, int length) {
        if (length <= 64) return null;
        try {
            byte[] body = Arrays.copyOfRange(data, 64, length);
            byte[] want = mac(key, body).getBytes(StandardCharsets.US_ASCII);
            byte[] got = Arrays.copyOfRange(data, 0, 64);
            if (!MessageDigest.isEqual(want, got)) return null;
            return new JSONObject(new String(body, StandardCharsets.UTF_8));
        } catch (Exception e) {
            return null;
        }
    }

    /**
     * `count` round trips to host:port, `gapMs` apart. Returns {samples: [{seq, t1, t2, t3, t4}],
     * lost, bad, run}: t1 and t4 this phone's monotonic clock, t2 and t3 the other end's, all in
     * microseconds; lost counts requests with no answer within `timeoutMs`, bad packets whose
     * code did not match the key.
     */
    static JSONObject exchange(String host, int port, String key, int count, int gapMs, int timeoutMs)
        throws Exception {
        return exchange(host, port, key, count, gapMs, timeoutMs, null);
    }

    /** As above, over `network` when it is not the default one (the app's hotspot joined). */
    static JSONObject exchange(
        String host,
        int port,
        String key,
        int count,
        int gapMs,
        int timeoutMs,
        android.net.Network network
    ) throws Exception {
        byte[] k = key.getBytes(StandardCharsets.UTF_8);
        InetAddress address = InetAddress.getByName(host);
        long run = new SecureRandom().nextInt(Integer.MAX_VALUE);
        JSONArray samples = new JSONArray();
        int lost = 0;
        int bad = 0;
        byte[] buffer = new byte[2048];
        try (DatagramSocket socket = new DatagramSocket()) {
            if (network != null) network.bindSocket(socket);
            socket.setSoTimeout(timeoutMs);
            JSONObject prev = null;
            for (int seq = 1; seq <= count; seq++) {
                JSONObject request = new JSONObject();
                request.put("v", 1);
                request.put("type", "clock");
                request.put("run", run);
                request.put("seq", seq);
                if (prev != null) request.put("prev", prev);
                long t1 = nowMicros();
                request.put("t1", t1);
                byte[] out = seal(k, request.toString());
                socket.send(new DatagramPacket(out, out.length, address, port));
                JSONObject reply = null;
                long t4 = 0;
                long deadline = t1 + timeoutMs * 1000L;
                while (reply == null && nowMicros() < deadline) {
                    DatagramPacket in = new DatagramPacket(buffer, buffer.length);
                    try {
                        socket.receive(in);
                    } catch (SocketTimeoutException e) {
                        break;
                    }
                    t4 = nowMicros();
                    JSONObject r = open(k, in.getData(), in.getLength());
                    if (r == null) {
                        bad++;
                    } else if (r.optLong("seq") == seq && r.optLong("t1") == t1) {
                        reply = r; // anything else is a late answer to an earlier request
                    }
                }
                if (reply == null) {
                    lost++;
                    prev = null;
                } else {
                    JSONObject sample = new JSONObject();
                    sample.put("seq", seq);
                    sample.put("t1", t1);
                    sample.put("t2", reply.getLong("t2"));
                    sample.put("t3", reply.getLong("t3"));
                    sample.put("t4", t4);
                    samples.put(sample);
                    prev = sample;
                }
                if (gapMs > 0) Thread.sleep(gapMs);
            }
            if (prev != null) {
                JSONObject report = new JSONObject();
                report.put("v", 1);
                report.put("type", "report");
                report.put("run", run);
                report.put("prev", prev);
                byte[] out = seal(k, report.toString());
                socket.send(new DatagramPacket(out, out.length, address, port));
            }
        }
        JSONObject result = new JSONObject();
        result.put("samples", samples);
        result.put("lost", lost);
        result.put("bad", bad);
        result.put("run", run);
        return result;
    }
}
