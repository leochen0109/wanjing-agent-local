// Copy the static export (out/) to ../web, replacing the previous build.
import { cpSync, existsSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
const here = dirname(fileURLToPath(import.meta.url));
const src = join(here, "..", "out");
const dst = join(here, "..", "..", "web");
if (!existsSync(join(src, "index.html"))) { console.error("out/index.html missing: run next build first"); process.exit(1); }
rmSync(dst, { recursive: true, force: true });
cpSync(src, dst, { recursive: true });
console.log(`published ${src} -> ${dst}`);
