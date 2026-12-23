// What two paired phones can dance, and what the host may send (SPEC 11, "Same content" and
// "Sending a drill to the partner"; P18 items 3 and 10). DOM-free.
//
// Each phone tells the other its drills as {build id: revision} (the pack's revision, the hash
// of the build's file list). A drill is one row per track and sequence (session.js's groups),
// with its normal and half-time builds; both phones must hold every build of the row at the
// same revision, since a WHAT? moves both to half time. A build served by `tango serve` has no
// revision: it matches the partner's build of the same id whatever its revision (only on the
// computer; a phone's drills all come from a pack).

export const PARTNER_LACKS = "Your partner doesn't have this drill.";
export const PARTNER_OLDER = "Your partner has another version of this drill.";
export const FROM_PARTNER = "From your partner";
export const SEND_NOTICE =
  "Drill packs contain music recordings. They are for your own devices and the partner you dance with. Send this drill only to your partner's phone.";

/** {build id: revision or null} of a list of builds. */
export function inventory(builds) {
  return Object.fromEntries(builds.map((b) => [b.id, b.revision ?? null]));
}

const buildsOf = (group) => [group.normal, group.half].filter(Boolean);

function sameRevision(mine, theirs) {
  return mine === null || mine === undefined || theirs === null || mine === theirs;
}

/**
 * One row per group: {group, both, why, lacks: [build], size, send}. `both`: the partner holds
 * every build of it; `lacks`: the builds it does not have, or has at another revision; `send`:
 * the host may offer them (every one is from this phone's pack store and was not itself
 * received from a partner). `local` is {build id: {revision, files, from}} of the pack store.
 */
export function drillRows(groups, partner, local = {}, { host = true } = {}) {
  return groups.map((group) => {
    const lacks = [];
    let older = false;
    for (const b of buildsOf(group)) {
      const has = Object.hasOwn(partner || {}, b.id);
      const mine = local[b.id]?.revision ?? b.revision ?? null;
      if (!has) lacks.push(b);
      else if (!sameRevision(mine, partner[b.id])) {
        lacks.push(b);
        older = true;
      }
    }
    const sendable = lacks.length > 0 && lacks.every((b) => local[b.id]?.files && local[b.id].from !== "partner");
    return {
      group,
      both: lacks.length === 0,
      why: lacks.length === 0 ? "" : older ? PARTNER_OLDER : PARTNER_LACKS,
      lacks,
      size: lacks.reduce((s, b) => s + (local[b.id]?.files || []).reduce((t, f) => t + f.size, 0), 0),
      send: host && sendable,
    };
  });
}

/** Whether a run of `group` may start: the partner holds every build of it. */
export function canStart(group, partner, local = {}) {
  return drillRows([group], partner, local)[0].both;
}

/** "Send to partner (4.1 MB)". */
export function sendLabel(bytes) {
  return `Send to partner (${(bytes / 2 ** 20).toFixed(1)} MB)`;
}
