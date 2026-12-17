// Renders a PNG of every model (and the line-up) with headless Chromium.
// Usage: node tools/render.mjs [outDir] [modelId...]
import { chromium } from 'playwright';
import http from 'node:http';
import { readFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outDir = path.resolve(process.argv[2] ?? path.join(root, 'docs/renders'));
const only = process.argv.slice(3);
const types = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json' };

const server = http.createServer(async (req, res) => {
  try {
    const p = path.join(root, decodeURIComponent(new URL(req.url, 'http://x').pathname));
    if (!p.startsWith(root)) throw new Error('outside');
    const file = p.endsWith('/') ? path.join(p, 'index.html') : p;
    const body = await readFile(file);
    res.writeHead(200, { 'content-type': types[path.extname(file)] ?? 'application/octet-stream' });
    res.end(body);
  } catch { res.writeHead(404); res.end(); }
}).listen(0);
const port = server.address().port;

const { MODELS } = await import('../src/models.js');
await mkdir(outDir, { recursive: true });
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1400, height: 800 }, deviceScaleFactor: 1 });
page.on('pageerror', (e) => console.error('pageerror', e.message));
const shots = (only.length ? only : [...MODELS.map((m) => m.id), 'lineup']);
for (const id of shots) {
  const cams = id === 'lineup' ? [['', '19,9,15']] : [['', '6.2,2.3,6.4'], ['-rear', '-6,2.5,-6.2'], ['-side', '0,1.1,9.5']];
  for (const [suffix, cam] of cams) {
    const q = id === 'lineup' ? 'view=lineup' : `model=${id}${process.env.Q ?? ""}`;
    await page.goto(`http://localhost:${port}/index.html?${q}&still=1&cam=${cam}`);
    await page.waitForFunction(() => window.__netra);
    await page.evaluate(() => window.__netra.frame());
    await page.screenshot({ path: path.join(outDir, `${id}${suffix}.png`) });
    console.log('rendered', id + suffix);
    if (id === 'lineup' || process.env.FRONT_ONLY) break;
  }
}
await browser.close();
server.close();
