// The words of two phones in sync (SPEC section 11, "Two phones in sync"; P18 item 9). DOM-free,
// so the tests can hold them to the SPEC.

/** Always on the pairing screen (and on the Two phones screen until pairing exists). */
export const DISCLAIMER = "Works best on two recent Android phones. If you feel out of step, tap along to re-sync.";

/**
 * Before Android's own dialog for the hotspot: "nearby devices" from Android 13, location
 * before it. The app reads no location and says so.
 */
export const HOTSPOT_BEFORE = {
  nearby:
    "To open a Wi-Fi hotspot for your partner's phone, Android asks you to let this app find nearby devices. " +
    "The app reads no location and looks for no one: the hotspot has no internet, and only the phone you " +
    "pair with joins it.",
  location:
    "To open a Wi-Fi hotspot for your partner's phone, Android asks you to let this app use this phone's " +
    "location, with Location switched on. The app reads no location: Android asks because Wi-Fi could " +
    "tell where you are. The hotspot has no internet, and only the phone you pair with joins it.",
};

export const HOTSPOT_LOCATION_OFF = "Switch Location on in Android's quick settings, then try again. The app reads no location.";
export const HOTSPOT_REFUSED =
  "Without that permission the app cannot open its hotspot. Turn on your phone's own hotspot in Android's " +
  "settings instead: no permission is needed.";

/** Way 3 of "Pairing", given in words when the app's hotspot will not start. */
export const HOTSPOT_BY_HAND = [
  "Turn on this phone's hotspot in Android's settings.",
  "Join it from the other device, as any Wi-Fi.",
  "Then type the address and key the other device shows.",
];

/** When a run of round trips would not pair (SPEC 11, "Clock"). */
export function linkRefusal(stats) {
  if ((stats.n || 0) < 8) return "The other device did not answer. Check the address and key, and that both are on one Wi-Fi.";
  if (stats.least > 30) {
    return `The Wi-Fi between the two is too slow (round trip ${stats.least.toFixed(0)} ms). Move closer to the router, or use the hotspot.`;
  }
  return `The clock readings disagree by ${stats.agree.toFixed(1)} ms. Try again, or use the hotspot.`;
}

const ms = (v) => `${Math.round(v)} ms`;

/** Settings' readout (SPEC: "Settings shows ... each phone's tap result and spread"). */
export function readout(taps, link) {
  const lines = Object.values(taps || {})
    .sort((a, b) => (b.at || 0) - (a.at || 0))
    .map((t) => `${t.name || "an output"}: ${ms(t.mine)} (spread ${ms(t.spread)})`);
  const parts = [];
  if (lines.length) parts.push(`Tap along · ${lines.join(" · ")}`);
  if (link) {
    parts.push(
      `Link · round trip ${link.least.toFixed(1)} ms` +
        (link.ratePpm !== undefined ? ` · rate difference ${link.ratePpm.toFixed(1)} ppm` : ""),
    );
  }
  return parts.join("\n");
}
