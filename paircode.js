// The pairing code (SPEC 11, "Pairing: a QR code, then Wi-Fi"; P18 item 3). DOM-free.
//
// The host shows a QR code of a link, and under it the same address and key as text. The link
// opens the app from the phone's own camera app (the app declares the scheme; no camera
// permission), or is pasted, or its text form typed:
//
//   tangosergeant://pair?a=192.168.43.1,10.0.0.5&p=47100&k=abcdefghjkmn[&s=<Wi-Fi>&w=<password>]
//   192.168.43.1:47100 abcd-efgh-jkmn
//
// `a` lists the host's addresses (the joiner tries each), `k` is the one-time session key, and
// `s`/`w` the app-opened hotspot's name and password when there is one. Nothing else: no name,
// no account.

export const SCHEME = "tangosergeant:";
export const DEFAULT_PORT = 47100;
export const KEY_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"; // tango sync peer's: no l, o, 0 or 1
export const KEY_LENGTH = 12;
const KEY_RE = new RegExp(`^[${KEY_ALPHABET}]{${KEY_LENGTH}}$`);
const ADDRESS_RE = /^(\d{1,3}(?:\.\d{1,3}){3}|[a-z0-9.-]+)(?::(\d{1,5}))?$/i;

/** A new session key: 12 of the alphabet, from `random()` bytes (crypto.getRandomValues). */
export function newKey(random = (n) => crypto.getRandomValues(new Uint8Array(n))) {
  const bytes = random(KEY_LENGTH * 2);
  let key = "";
  for (let i = 0; key.length < KEY_LENGTH && i < bytes.length; i++) {
    if (bytes[i] < 256 - (256 % KEY_ALPHABET.length)) key += KEY_ALPHABET[bytes[i] % KEY_ALPHABET.length];
  }
  return key.length === KEY_LENGTH ? key : newKey(random);
}

export const showKey = (key) => key.match(/.{1,4}/g).join("-");
const cleanKey = (text) => String(text || "").toLowerCase().replace(/[\s-]/g, "");

/** The link a QR code carries. */
export function pairLink({ addresses, port = DEFAULT_PORT, key, ssid = null, password = null }) {
  const q = new URLSearchParams({ a: addresses.join(","), p: String(port), k: key });
  if (ssid) q.set("s", ssid);
  if (password) q.set("w", password);
  return `${SCHEME}//pair?${q}`;
}

/** The text under the code: one line per address, "address:port key". */
export function textLines({ addresses, port = DEFAULT_PORT, key }) {
  return addresses.map((a) => `${a}:${port} ${showKey(key)}`);
}

function checkAddress(a) {
  const m = String(a).match(ADDRESS_RE);
  if (!m) throw new Error("The address is not right: four numbers with dots, then :port.");
  return m;
}

/**
 * What the joiner scanned, pasted or typed: {addresses, port, key, ssid, password}. Throws with
 * what is wrong, in words for the screen.
 */
export function parsePair(text) {
  const raw = String(text || "").trim();
  if (!raw) throw new Error("Scan the code on your partner's phone, or type the line under it.");
  if (raw.toLowerCase().startsWith(SCHEME)) {
    const q = new URLSearchParams(raw.slice(raw.indexOf("?") + 1));
    const addresses = (q.get("a") || "").split(",").filter(Boolean);
    if (!addresses.length) throw new Error("That code has no address in it.");
    for (const a of addresses) checkAddress(a);
    const key = cleanKey(q.get("k"));
    if (!KEY_RE.test(key)) throw new Error("That code's key is not right.");
    const port = Number(q.get("p") || DEFAULT_PORT);
    return { addresses, port, key, ssid: q.get("s") || null, password: q.get("w") || null };
  }
  const parts = raw.split(/\s+/);
  if (parts.length < 2) throw new Error("Type the address and the key, as your partner's phone shows them.");
  const [address, ...rest] = parts;
  const m = checkAddress(address);
  const key = cleanKey(rest.join(""));
  if (!KEY_RE.test(key)) throw new Error("The key is 12 letters and digits, as your partner's phone shows it.");
  return { addresses: [m[1]], port: Number(m[2] || DEFAULT_PORT), key, ssid: null, password: null };
}

/** The phone's addresses worth putting in the code, Wi-Fi and hotspot first ("wlan0 192.168.1.5"). */
export function codeAddresses(lines) {
  const parsed = (lines || [])
    .map((l) => String(l).trim().split(/\s+/))
    .map((p) => (p.length > 1 ? { nif: p[0], ip: p[1] } : { nif: "", ip: p[0] }))
    .filter((a) => /^\d{1,3}(\.\d{1,3}){3}$/.test(a.ip) && !/^(127\.|169\.254\.|0\.)/.test(a.ip));
  const rank = (a) => (/^(wlan|ap|swlan|softap)/.test(a.nif) ? 0 : /^rmnet|^ccmni|^v4-/.test(a.nif) ? 2 : 1);
  return [...new Set(parsed.sort((a, b) => rank(a) - rank(b)).filter((a) => rank(a) < 2).map((a) => a.ip))].slice(0, 3);
}
