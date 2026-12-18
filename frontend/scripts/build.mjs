import { execFileSync } from "node:child_process";
import { readFile, rm, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "vite";

const modeIndex = process.argv.indexOf("--mode");
const mode = modeIndex === -1 ? undefined : process.argv[modeIndex + 1];
if (modeIndex !== -1 && !mode) throw new Error("Missing value for --mode.");

execFileSync(
  process.execPath,
  ["node_modules/typescript/bin/tsc", "--noEmit"],
  { stdio: "inherit" },
);

const viteOptions = mode ? { mode } : {};
await build(viteOptions);

const prerenderDir = resolve("node_modules/.cache/pixshift-prerender");
await rm(prerenderDir, { recursive: true, force: true });

try {
  await build({
    ...viteOptions,
    build: {
      ssr: "src/entry-server.tsx",
      outDir: prerenderDir,
      emptyOutDir: true,
    },
  });

  const { render } = await import(
    pathToFileURL(resolve(prerenderDir, "entry-server.js")).href
  );
  const indexPath = resolve("dist/index.html");
  const html = await readFile(indexPath, "utf8");
  const root = '<div id="root"></div>';
  const markup = render();

  if (!html.includes(root) || !markup.includes("Online image converter")) {
    throw new Error("Could not prerender the PixShift homepage.");
  }

  await writeFile(indexPath, html.replace(root, `<div id="root">${markup}</div>`));
} finally {
  await rm(prerenderDir, { recursive: true, force: true });
}
