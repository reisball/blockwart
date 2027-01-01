import { build } from "esbuild";
import { compile } from "svelte/compiler";
import { readFile, mkdir, copyFile, writeFile } from "node:fs/promises";
await mkdir("dist", { recursive: true });
await build({
  entryPoints: ["web/main.js"],
  bundle: true,
  minify: true,
  conditions: ["svelte", "browser"],
  outfile: "dist/app.js",
  plugins: [
    {
      name: "svelte",
      setup(b) {
        b.onLoad({ filter: /\.svelte$/ }, async ({ path }) => ({
          contents: compile(await readFile(path, "utf8"), { filename: path, generate: "client" }).js.code,
          loader: "js",
        }));
      },
    },
  ],
});
const html = await readFile("web/index.html", "utf8");
const guides = await Promise.all(
  ["en", "de"].map(async (locale) => {
    const name = locale === "en" ? "Agent-Start.md" : "Agent-Start.de.md";
    const guide = (await readFile(name, "utf8"))
      .replaceAll("\r\n", "\n")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
    return '<article id="agent-start-' + locale + '" lang="' + locale + '" hidden>' + guide + "</article>";
  }),
);
await writeFile(
  "dist/index.html",
  html.replace('<div id="app"></div>', '<div id="app"></div>' + guides.join("")),
);
await copyFile("web/plattenblick.svg", "dist/plattenblick.svg");
await copyFile("examples/beispiel.json", "dist/example.json");
await copyFile("skills/blockwart/SKILL.md", "dist/SKILL.md");
