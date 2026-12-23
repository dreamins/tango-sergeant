// Pairing guides the user (SPEC 11, "Pairing guides the user"): what every pairing screen says
// and its one next step. DOM-free, so Node holds each state to the SPEC; pairui.js draws what
// `pairGuide` returns and nothing else on the pairing screens.
//
// pairGuide(situation) -> {state, say, primary, secondary, wait, roles, code, under, other}
//   say        one or two lines, never only a status
//   primary    {label, action}: the one button; null only on a wait
//   secondary  {label, action}: at most one quiet text link, or null
//   wait       {say, ms, then: [states]}: a progress line with its time limit and what it becomes
//   roles      the role sentence with "Swap" beside it (the first screen and every code screen)
//   code       whether the QR box and the typed lines are shown
//   under      the line under the code, or ""
//   other      the first screen's second button {label, action, note}

import { HOTSPOT_BY_HAND } from "./syncwords.js?v=5b19aa4f358c";

export const POLL_MS = 2000; // H2 and H7 look for an address this often
export const HOTSPOT_MS = 15_000; // H3
export const JOIN_WIFI_MS = 20_000; // J3
export const REACH_MS = 4000; // J4, for each address

const HOST = ["H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8"];
const JOINER = ["J1", "J2", "J3", "J4", "J5", "J6", "J7", "J8"];
const CONNECTED = ["C1", "C2", "C3", "C4", "C5"];
export const STATES = ["first", "browser", ...HOST, ...JOINER, ...CONNECTED];

const other = (role) => (role === "follower" ? "leader" : "follower");

/** "You lead." or "You follow." (the first screen). */
export const roleShort = (role) => (role === "follower" ? "You follow." : "You lead.");

/** "You lead, your partner follows." or the other way (the code screens and C1). */
export const roleLine = (role) => (role === "follower" ? "You follow, your partner leads." : "You lead, your partner follows.");

export const JOIN_NOTE = "You take the other role than your partner's phone.";

/** The one sentence about Android's permission, from Android 13 "nearby devices", before it location. */
export function permissionLine(sdk) {
  return sdk && sdk >= 33
    ? "Android will ask to let the app find nearby devices: it looks for no one and reads no location."
    : "Android will ask to let the app use location, with Location on: it reads no location.";
}

/** H7's "Show me how": today's three steps, and where the hotspot is on a phone without its page. */
export function byHand(noHotspotPage = false) {
  const steps = HOTSPOT_BY_HAND.map((s, i) => `${i + 1}. ${s}`);
  if (noHotspotPage) steps.push("This phone has no hotspot page of its own: it is under its network settings.");
  return steps.join(" ");
}

const act = (label, action) => ({ label, action });

/**
 * What the pairing screen in `situation.state` says and does. The situation also carries: role
 * ("leader" | "follower", this phone's setting), sdk (Android's version), address (H7: the phone
 * has an address now), ssid and password (J5), drill and size (C2), progress (C3), wanted (C1 on
 * the joiner: its role setting before the host gave it the other).
 */
export function pairGuide(situation) {
  const s = situation || {};
  const role = s.role === "follower" ? "follower" : "leader";
  const g = { state: s.state, say: "", primary: null, secondary: null, wait: null, roles: null, code: false, under: "", other: null };
  switch (s.state) {
    case "first":
      return {
        ...g,
        say: roleShort(role),
        roles: roleShort(role),
        primary: act("Show a code", "host"),
        other: { label: "Join your partner", action: "join", note: JOIN_NOTE },
      };
    case "browser":
      return {
        ...g,
        say: "In a browser the app pairs only with your computer. Run tango sync pair there and type the line it shows.",
        primary: act("Join", "join-typed"),
      };

    // ---------- the host ----------
    case "H1":
      return {
        ...g,
        say: "Your partner points their camera at this code.",
        code: true,
        roles: roleLine(role),
        primary: act("It doesn't connect", "hotspot-offer"),
      };
    case "H2":
      return {
        ...g,
        say: `No Wi-Fi you both reach here. This phone can open its own, just for the two of you. ${permissionLine(s.sdk)}`,
        primary: act("Open hotspot", "hotspot"),
      };
    case "H3":
      return { ...g, say: "Opening the hotspot…", wait: { say: "Opening the hotspot…", ms: HOTSPOT_MS, then: ["H4", "H5", "H6", "H7"] } };
    case "H4":
      return {
        ...g,
        say: "Your partner points their camera at this code. Their phone joins by itself.",
        code: true,
        roles: roleLine(role),
        primary: act("It doesn't connect", "by-hand"),
      };
    case "H5":
      return {
        ...g,
        say: "Android asks this permission for any hotspot. The app locates nothing.",
        primary: act("Allow", "allow"),
      };
    case "H6":
      return {
        ...g,
        say: "Turn Location on for a moment. Android needs it to open a hotspot.",
        primary: act("Open Location settings", "settings-location"),
      };
    case "H7":
      return {
        ...g,
        say: "Open this phone's own hotspot, then come back.",
        code: Boolean(s.address),
        roles: s.address ? roleLine(role) : null,
        under: s.address ? "Your partner joins this phone's hotspot in their Wi-Fi settings first." : "",
        primary: act("Open hotspot settings", "settings-hotspot"),
        secondary: act("Show me how", "how"),
      };
    case "H8":
      return { ...g, say: "Could not start. Close other copies of the app.", primary: act("Try again", "host") };

    // ---------- the joiner ----------
    case "J1":
      return {
        ...g,
        say: "Point this phone's camera at your partner's code.",
        primary: act("Open the camera", "camera"),
        secondary: act("Type it instead", "typed"),
      };
    case "J2":
      return { ...g, say: "Type the line under your partner's code.", primary: act("Join", "join-typed") };
    case "J3":
      return { ...g, say: "Joining your partner's hotspot…", wait: { say: "Joining your partner's hotspot…", ms: JOIN_WIFI_MS, then: ["J4", "J5"] } };
    case "J4":
      return { ...g, say: "Finding your partner…", wait: { say: "Finding your partner…", ms: REACH_MS, then: ["C1", "J6", "J8"] } };
    case "J5":
      return {
        ...g,
        say: `Join the Wi-Fi ${s.ssid || ""} yourself. Password: ${s.password || ""}.`,
        primary: act("Open Wi-Fi settings", "settings-wifi"),
      };
    case "J6":
      return {
        ...g,
        say: "Your partner's phone didn't answer: you are on different networks. Ask them to tap It doesn't connect, then scan again.",
        primary: act("Scan again", "scan"),
      };
    case "J7":
      return { ...g, say: "That is not a code from this app.", primary: act("Try again", "scan") };
    case "J8":
      return { ...g, say: "Your two apps are different versions. Update both, then pair again.", primary: act("Update the app", "update") };

    // ---------- both phones, once the link is up ----------
    case "C1": {
      const lines = [`Connected. ${roleLine(role)}`];
      if (s.wanted && s.wanted !== role) {
        lines.push(`Your partner's phone ${role === "follower" ? "leads, so this one follows" : "follows, so this one leads"} for now.`);
      }
      return { ...g, say: lines.join(" "), primary: act("Ready", "ready") };
    }
    case "C2":
      return {
        ...g,
        say: `Your partner doesn't have ${s.drill || "this drill"}.`,
        primary: act(`Send it${s.size ? ` (${s.size})` : ""}`, "send"),
      };
    case "C3": {
      const line = `Getting ${s.drill || "the drill"} from your partner…${s.progress ? ` ${s.progress}` : ""}`;
      return { ...g, say: line, wait: { say: line, ms: null, then: ["C1", "C4"] }, primary: act("Cancel", "cancel") };
    }
    case "C4":
      return { ...g, say: "Pick a drill you both have.", primary: act("Show the drills we both have", "both") };
    case "C5":
      return { ...g, say: "Lost your partner.", primary: act("Reconnect", "reconnect") };
  }
  throw new Error(`no pairing state ${s.state}`);
}

/** The role the joiner takes: the other than the host's. */
export const joinerRole = (hostRole) => other(hostRole);

/**
 * The host's first state after "Show a code" or after a wait: a code on shared Wi-Fi when the
 * phone has an address, else the hotspot offer. (H8 is the listener failing; the caller knows.)
 */
export const hostStart = (addresses) => (addresses?.length ? "H1" : "H2");

/** Android's refusal of the hotspot picks a state, never shown raw (SPEC: "Copy"). */
export function hotspotFailed(err) {
  if (err?.code === "denied" || err?.code === "denied-always") return "H5";
  if (err?.code === "location-off") return "H6";
  return "H7";
}
