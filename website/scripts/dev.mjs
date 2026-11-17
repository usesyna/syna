// Serves dist/ on http://localhost:4321 and rebuilds when a source file changes.
import { spawnSync } from 'node:child_process';
import { createReadStream, existsSync, statSync, watch } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = join(fileURLToPath(import.meta.url), '..', '..');
const DIST = join(SITE, 'dist');
const PORT = Number(process.env.PORT || 4321);
const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
};

function build() {
  const result = spawnSync(process.execPath, [join(SITE, 'scripts', 'build.mjs')], { stdio: 'inherit' });
  if (result.status !== 0) console.error('Build failed: the previous output is still served.');
}

build();

let timer = null;
const rebuild = () => {
  clearTimeout(timer);
  timer = setTimeout(build, 120);
};
for (const dir of ['src', 'docs', 'assets', 'scripts']) {
  watch(join(SITE, dir), { recursive: true }, rebuild);
}
for (const file of ['.env.example', '.env.production.example']) watch(join(SITE, '..', file), rebuild);

createServer((request, response) => {
  const path = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
  let file = normalize(join(DIST, path));
  if (!file.startsWith(DIST)) {
    response.writeHead(403).end();
    return;
  }
  if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
  if (!existsSync(file)) {
    response.writeHead(404, { 'content-type': TYPES['.html'] });
    createReadStream(join(DIST, '404.html')).pipe(response);
    return;
  }
  response.writeHead(200, { 'content-type': TYPES[extname(file)] || 'application/octet-stream', 'cache-control': 'no-cache' });
  createReadStream(file).pipe(response);
}).listen(PORT, () => console.log(`Serving the site on http://localhost:${PORT}`));
