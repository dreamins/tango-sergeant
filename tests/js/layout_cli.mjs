// For tests/test_app.py: the size and lines of each {text, mode} in the JSON file argv[2].
import { readFileSync } from "node:fs";
import { commandSize, wrap } from "../../app/layout.js";

const items = JSON.parse(readFileSync(process.argv[2], "utf8"));
const out = items.map(({ text, mode }) => {
  const size = commandSize(text, mode);
  return { text, mode, size, lines: wrap(text, size) };
});
process.stdout.write(JSON.stringify(out));
