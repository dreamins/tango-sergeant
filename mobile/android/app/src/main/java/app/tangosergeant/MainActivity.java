package app.tangosergeant;

import android.content.Context;
import android.os.Bundle;
import android.util.Log;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebView;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.WebViewListener;
import java.io.PrintWriter;
import java.io.StringWriter;

public class MainActivity extends BridgeActivity {

    /** Where the last crash or lost page is kept until the page has read it (TangoNativePlugin.lastExit). */
    static final String PREFS = "tango";
    static final String LAST_EXIT = "lastExit";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        recordCrashes(getApplicationContext());
        registerPlugin(TangoNativePlugin.class); // before the bridge starts
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        if (getBridge() != null) {
            getBridge()
                .addWebViewListener(
                    new WebViewListener() {
                        // The page's process ended (out of memory, or it crashed): by default the
                        // whole app is closed with it. Start the page again instead, and say why.
                        @Override
                        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                            String why = detail.didCrash() ? "The page crashed" : "The page was closed by Android (out of memory)";
                            remember(getApplicationContext(), why + ", during or after: " + view.getUrl());
                            recreate();
                            return true;
                        }
                    }
                );
        }
    }

    static void remember(Context context, String text) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(LAST_EXIT, text).commit();
    }

    /** A crash of the app itself: its stack trace is kept for the next start, then Android's handler runs. */
    private static void recordCrashes(Context context) {
        Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        if (previous instanceof Recorder) return;
        Thread.setDefaultUncaughtExceptionHandler(new Recorder(context, previous));
    }

    private static final class Recorder implements Thread.UncaughtExceptionHandler {

        private final Context context;
        private final Thread.UncaughtExceptionHandler previous;

        Recorder(Context context, Thread.UncaughtExceptionHandler previous) {
            this.context = context;
            this.previous = previous;
        }

        @Override
        public void uncaughtException(Thread thread, Throwable error) {
            try {
                StringWriter trace = new StringWriter();
                error.printStackTrace(new PrintWriter(trace));
                String text = trace.toString();
                remember(context, "The app crashed: " + (text.length() > 2000 ? text.substring(0, 2000) : text));
            } catch (Throwable ignored) {
                Log.w("TangoSergeant", "could not record the crash");
            }
            if (previous != null) previous.uncaughtException(thread, error);
        }
    }
}
