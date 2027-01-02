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
        // Send scoped styles through esbuild so they ship in the same CSS
        // asset as the application stylesheet, without runtime style injection.
        const styles = new Map();
        b.onResolve({ filter: /^component-css:/ }, ({ path }) => ({
          path: path.slice("component-css:".length),
          namespace: "component-css",
        }));
        b.onLoad({ filter: /.*/, namespace: "component-css" }, ({ path }) => ({
          contents: styles.get(path),
          loader: "css",
        }));
        b.onLoad({ filter: /\.svelte$/ }, async ({ path }) => {
          const { js, css } = compile(await readFile(path, "utf8"), {
            filename: path, generate: "client", css: "external",
          });
          let contents = js.code;
          if (css?.code) {
            styles.set(path, css.code);
            contents += "\nimport " + JSON.stringify("component-css:" + path);
          }
          return { contents, loader: "js" };
        });
      },
    },
  ],
});
const html = await readFile("web/index.html", "utf8");
const guides = await Promise.all(
  ["en", "de"].map(async (locale) => {
    const name = locale === "en" ? "agent-setup.md" : "agent-setup-de.md";
    const guide = (await readFile("docs/" + name, "utf8"))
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
