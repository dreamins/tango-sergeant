package app.tangosergeant;

import android.net.Network;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.SocketAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/**
 * The pair link between two phones (SPEC section 11, "Two phones in sync"; P18 stage B): one UDP
 * socket, every packet sealed as in ClockLink (HMAC-SHA256 under the session key). The host
 * listens on a port it puts in its QR code; the joiner dials it.
 *
 * <p>A clock request is answered here, at the socket, with t2 stamped as it arrives and t3 as the
 * answer leaves, so the page's timers never touch the clock exchange. Every other packet whose
 * code matches goes to the page (app/pairlink.js) as its JSON; one whose code does not match is
 * dropped and counted. The listener answers whoever last sent it a packet that is not a clock
 * request (the joiner's clock exchange comes from a socket of its own).
 */
final class PairLink {

    interface Sink {
        void packet(String json);
    }

    private final byte[] key;
    private final DatagramSocket socket;
    private final boolean listener;
    private final Sink sink;
    private volatile SocketAddress peer;
    private volatile boolean running = true;
    private final Thread reader;
    volatile int bad;

    private PairLink(String key, DatagramSocket socket, boolean listener, SocketAddress peer, Sink sink) {
        this.key = key.getBytes(StandardCharsets.UTF_8);
        this.socket = socket;
        this.listener = listener;
        this.peer = peer;
        this.sink = sink;
        this.reader = new Thread(this::read, "pair-link");
        this.reader.setDaemon(true);
        this.reader.start();
    }

    /** Listen on `port` (0: any free one). */
    static PairLink listen(int port, String key, Sink sink) throws Exception {
        DatagramSocket socket = new DatagramSocket(null);
        socket.setReuseAddress(true);
        socket.bind(new InetSocketAddress(port));
        return new PairLink(key, socket, true, null, sink);
    }

    /** Dial host:port; over `network` when it is the app's hotspot joined without internet. */
    static PairLink dial(String host, int port, String key, Network network, Sink sink) throws Exception {
        DatagramSocket socket = new DatagramSocket();
        if (network != null) network.bindSocket(socket);
        return new PairLink(key, socket, false, new InetSocketAddress(InetAddress.getByName(host), port), sink);
    }

    int port() {
        return socket.getLocalPort();
    }

    /** Seal and send a packet's JSON to the other end (nothing yet when no one has called in). */
    void send(String json) throws Exception {
        SocketAddress to = peer;
        if (to == null) return;
        byte[] out = ClockLink.seal(key, json);
        socket.send(new DatagramPacket(out, out.length, to));
    }

    private void read() {
        byte[] buffer = new byte[65536];
        try {
            socket.setSoTimeout(500);
        } catch (Exception ignored) {}
        while (running) {
            DatagramPacket in = new DatagramPacket(buffer, buffer.length);
            try {
                socket.receive(in);
            } catch (SocketTimeoutException e) {
                continue;
            } catch (Exception e) {
                if (!running) return;
                continue;
            }
            long t2 = ClockLink.nowMicros();
            JSONObject m = ClockLink.open(key, in.getData(), in.getLength());
            if (m == null) {
                bad++;
                continue;
            }
            String type = m.optString("type");
            try {
                if (type.equals("clock")) {
                    JSONObject reply = new JSONObject();
                    reply.put("v", 1);
                    reply.put("type", "clock");
                    reply.put("run", m.opt("run"));
                    reply.put("seq", m.opt("seq"));
                    reply.put("t1", m.opt("t1"));
                    reply.put("t2", t2);
                    reply.put("t3", ClockLink.nowMicros());
                    byte[] out = ClockLink.seal(key, reply.toString());
                    socket.send(new DatagramPacket(out, out.length, in.getSocketAddress()));
                    continue;
                }
                if (type.equals("report")) continue;
                if (listener) peer = in.getSocketAddress();
                sink.packet(m.toString());
            } catch (Exception ignored) {
                // one packet; the link's own resends carry on
            }
        }
    }

    void close() {
        running = false;
        socket.close();
    }
}
