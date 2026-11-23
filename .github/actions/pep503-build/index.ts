// @ts-nocheck

import fs from "node:fs/promises";
import path from "path";
import { Hono } from "hono";
import { toSSG, ssgParams } from "hono/ssg";

type WheelsJSONContent = {
    [x: string]: string[]
}

const WHEEL_NAME_RE = /([^/'"]+\.whl)/;

const page = (title: string, links: string[]) => `<!DOCTYPE html>
<html>
    <head>
        <title>${title}</title>
        <meta charset="UTF-8">
        <meta name="pypi:repository-version" content="1.0">
    </head>
    <body>
        <h1>${title}</h1>
        ${links.join("<br>\n        ")}<br>
    </body>
</html>`;

const getApp = (wheels: WheelsJSONContent, subdir: str) => {
    const packages = Object.keys(wheels).sort();
    return new Hono().
        get("/__wheels", c => c.html(page(
            `Index of __wheels`,
            Object.values(wheels).flat().map((url => `<a href="${url}">${url}</a>`))
        )))
        .get("/__wheels.json", c => c.json(wheels))
        .get("/", c => c.html(page(
            "Simple Package Repository",
            packages.map(p => `<a href="${p}/">${p}</a>`)
        )))
        .get("/:package/",
            ssgParams(() => packages.map(p => ({ package: p }))),
            c => {
                const name = c.req.param("package");
                const key = packages.find(p => p === name);

                return c.html(page(name, wheels[key as keyof typeof wheels].map(url =>
                    `<a href="${url}">${
                    // wheel name
                    url.match(WHEEL_NAME_RE)?.[1] ?? url
                    }</a>`
                )));
            }
        );
}

async function main() {
    const wheelsJSONPath = process.argv[2];
    const distPath = process.argv[3];

    const content = await fs.readFile(wheelsJSONPath, 'utf8');
    const wheels: WheelsJSONContent = JSON.parse(content);

    const app = getApp(wheels);
    await toSSG(app, fs, { dir: distPath });
}

await main()