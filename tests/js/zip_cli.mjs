// Read a zip with the app's reader (app/packs.js readZip), for tests/test_pack.py: prints
// {name: sha256 of the content} as JSON.
// Usage: node zip_cli.mjs <file.zip>
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { readZip } from "../../app/packs.js";

const blob = new Blob([readFileSync(process.argv[2])]);
const entries = await readZip(blob);
const out = {};
for (const [name, entry] of entries) {
  out[name] = createHash("sha256").update(Buffer.from(await entry.read())).digest("hex");
}
console.log(JSON.stringify(out));
