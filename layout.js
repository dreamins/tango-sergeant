// The drill screen's type sizes (SPEC 11, "The drill screen"). DOM-free, so Node tests it.

/** The sizes the big word may take, in u (1% of the words' column), largest first. */
export const LADDER = [30, 20, 15, 11];
/** The Now band's height in u: the room a word or an announcement has. */
export const BAND = 42;
/** A step's cue is at most 20 u, and has 20 u of the band (the footwork and chest lines below). */
export const STEP = 20;
/** The width of a capital, as a share of the type size: what the letters-per-line rule assumes. */
export const LETTER = 0.66;

/** How many letters fit on a line of the column at `size` u. */
export function lettersPerLine(size) {
  return Math.floor(100 / (LETTER * size));
}

/**
 * The lines `text` takes at `size` u, wrapped at spaces only, or null if a word is longer than a
 * line (it would have to break inside the word).
 */
export function wrap(text, size) {
  const perLine = lettersPerLine(size);
  const lines = [];
  for (const word of String(text).split(/\s+/).filter(Boolean)) {
    if (word.length > perLine) return null;
    const last = lines.length ? lines[lines.length - 1] : null;
    if (last !== null && last.length + 1 + word.length <= perLine) lines[lines.length - 1] = `${last} ${word}`;
    else lines.push(word);
  }
  return lines;
}

/**
 * The command's size in u: the largest on the ladder at which its words, wrapped at spaces,
 * need no more than the band's height (a step: at most 20 u, in 20 u of height). `mode` is the
 * screen's mode ("step" for a step's cue; anything else is a count, a word or an announcement).
 * Never breaks inside a word; when nothing fits, the smallest size.
 */
export function commandSize(text, mode = "count") {
  const step = mode === "step";
  const cap = step ? STEP : LADDER[0];
  const room = step ? STEP : BAND;
  for (const size of LADDER) {
    if (size > cap) continue;
    const lines = wrap(text, size);
    if (lines && lines.length * size <= room) return size;
  }
  return LADDER[LADDER.length - 1];
}
