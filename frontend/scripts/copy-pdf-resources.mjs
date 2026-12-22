import {cp, mkdir} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {dirname, resolve} from 'node:path';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const source = resolve(root, 'node_modules/pdfjs-dist');
const target = resolve(root, 'public/pdfjs');
await mkdir(target, {recursive: true});
for (const item of ['cmaps', 'standard_fonts', 'LICENSE']) {
  await cp(resolve(source, item), resolve(target, item), {recursive: true, force: true});
}
