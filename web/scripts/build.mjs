// npm run build: a standalone production build the Companion's launcher can run with `node`, on Windows, macOS
// and Linux alike.
//  1. next build, with telemetry off: nothing leaves the machine, Next.js usage data included.
//  2. copy .next/static and public/ next to the standalone server, which Next.js leaves out of `standalone`
//     (Next.js docs, next.config "output": they're expected to come from a CDN otherwise).
import { spawnSync } from "node:child_process";
import { cpSync, existsSync } from "node:fs";
import { join } from "node:path";

const env = { ...process.env, NEXT_TELEMETRY_DISABLED: "1" };
// One command string: Windows runs .cmd files through a shell, and Node warns about separate args with shell.
const next = join("node_modules", ".bin", process.platform === "win32" ? "next.cmd" : "next");
const built = spawnSync(`${next} build`, { stdio: "inherit", env, shell: true });
if (built.status !== 0) process.exit(built.status ?? 1);

const dist = process.env.COMPANION_WEB_DIST || ".next";   // next.config.ts reads the same variable
const standalone = join(dist, "standalone");
cpSync(join(dist, "static"), join(standalone, dist, "static"), { recursive: true });
if (existsSync("public")) cpSync("public", join(standalone, "public"), { recursive: true });
console.log(`\n  Built: node ${join(standalone, "server.js")} (the launcher starts it at /app)`);
