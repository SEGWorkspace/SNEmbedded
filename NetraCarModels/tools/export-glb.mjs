// Exports every NetraInno HyperDrive model to models/<id>.glb (binary glTF 2.0).
// Usage: node tools/export-glb.mjs [modelId...]
import { writeFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js';
import { buildCar } from '../src/carFactory.js';
import { MODELS } from '../src/models.js';

// GLTFExporter uses the browser FileReader API; Node only has Blob.
globalThis.FileReader ??= class {
  async readAsArrayBuffer(blob) { this.result = await blob.arrayBuffer(); this.onloadend?.(); }
  async readAsDataURL(blob) {
    const b64 = Buffer.from(await blob.arrayBuffer()).toString('base64');
    this.result = `data:${blob.type || 'application/octet-stream'};base64,${b64}`;
    this.onloadend?.();
  }
};

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outDir = path.join(root, 'models');
await mkdir(outDir, { recursive: true });
const only = process.argv.slice(2);
for (const spec of MODELS.filter((m) => !only.length || only.includes(m.id))) {
  const car = buildCar(spec);
  const glb = await new GLTFExporter().parseAsync(car, { binary: true });
  const file = path.join(outDir, `NetraInno_HyperDrive_${spec.name}.glb`);
  await writeFile(file, Buffer.from(glb));
  console.log(`${spec.segment.padEnd(26)} ${path.relative(root, file)}  ${(glb.byteLength / 1024 / 1024).toFixed(2)} MB`);
}
