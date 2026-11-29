// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
// Sidecar Chromium CDP proxy (:9222 -> 127.0.0.1:9223) con reescritura de cabecera Host para Karate UI.

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';

const PUBLIC_PORT = Number.parseInt(process.env.CDP_PUBLIC_PORT || '9222', 10);
const INTERNAL_PORT = Number.parseInt(process.env.CDP_INTERNAL_PORT || '9223', 10);
const PROFILE_DIR = process.env.CHROME_PROFILE_DIR || '/tmp/chrome-e2e-profile';

function findChromeBinary() {
  const roots = ['/ms-playwright'];
  for (const root of roots) {
    if (!fs.existsSync(root)) continue;
    const entries = fs.readdirSync(root).filter((d) => d.startsWith('chromium-')).sort().reverse();
    for (const entry of entries) {
      const candidate = path.join(root, entry, 'chrome-linux', 'chrome');
      if (fs.existsSync(candidate)) return candidate;
    }
  }
  for (const sysBin of ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser']) {
    if (fs.existsSync(sysBin)) return sysBin;
  }
  throw new Error('No se encontró binario Chrome/Chromium en /ms-playwright ni en el sistema.');
}

fs.mkdirSync(PROFILE_DIR, { recursive: true });
const chromeBin = findChromeBinary();

const KEEPALIVE_URL = 'data:text/html;charset=utf-8,%3Ctitle%3Ekeeplive%3C%2Ftitle%3E';

const chromeArgs = [
  '--headless=new',
  '--no-sandbox',
  '--disable-dev-shm-usage',
  '--disable-gpu',
  '--enable-automation',
  '--disable-background-networking',
  '--no-first-run',
  '--no-default-browser-check',
  `--user-data-dir=${PROFILE_DIR}`,
  '--remote-debugging-address=127.0.0.1',
  `--remote-debugging-port=${INTERNAL_PORT}`,
  '--remote-allow-origins=*',
  '--window-size=1440,900',
  KEEPALIVE_URL,
];

const chromeProc = spawn(chromeBin, chromeArgs, { stdio: ['ignore', 'pipe', 'pipe'] });
chromeProc.stdout.on('data', (chunk) => process.stdout.write(`[chrome] ${chunk}`));
chromeProc.stderr.on('data', (chunk) => process.stderr.write(`[chrome] ${chunk}`));
chromeProc.on('exit', (code, signal) => {
  console.error(`[chrome_cdp_proxy] Chromium salió (code=${code}, signal=${signal}).`);
  process.exit(code ?? 1);
});

function checkChromeReady() {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${INTERNAL_PORT}/json/version`, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(1500, () => {
      req.destroy();
      resolve(false);
    });
  });
}

function rewriteBodyHost(bodyText, incomingHost) {
  if (!incomingHost) return bodyText;
  return bodyText
    .replaceAll(`127.0.0.1:${INTERNAL_PORT}`, incomingHost)
    .replaceAll(`localhost:${INTERNAL_PORT}`, incomingHost);
}

function internalRequest(method, reqPath) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: INTERNAL_PORT,
        path: reqPath,
        method,
        headers: { host: `127.0.0.1:${INTERNAL_PORT}` },
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({ status: res.statusCode || 500, body: Buffer.concat(chunks).toString('utf8') }));
      },
    );
    req.setTimeout(5000, () => req.destroy(new Error(`Timeout interno CDP (${method} ${reqPath})`)));
    req.on('error', reject);
    req.end();
  });
}

let targetLockQueue = Promise.resolve();

function withTargetLock(fn) {
  const run = targetLockQueue.then(fn, fn);
  targetLockQueue = run.catch(() => {});
  return run;
}

async function ensureFreshTargetAndFilter(rawText, incomingHost) {
  return withTargetLock(async () => {
    let targets = [];
    try {
      const latest = await internalRequest('GET', '/json');
      targets = JSON.parse(latest.body);
    } catch {
      try {
        targets = JSON.parse(rawText);
      } catch {
        return rewriteBodyHost(rawText, incomingHost);
      }
    }
    if (!Array.isArray(targets)) return rewriteBodyHost(rawText, incomingHost);

    const stalePages = targets.filter(
      (t) =>
        t &&
        t.type === 'page' &&
        typeof t.id === 'string' &&
        typeof t.url === 'string' &&
        !t.url.startsWith('data:text/html'),
    );
    await Promise.all(
      stalePages.map((stale) =>
        internalRequest('GET', `/json/close/${encodeURIComponent(stale.id)}`).catch(() => null),
      ),
    );

    let usable = [];
    let created = await internalRequest('PUT', '/json/new?about:blank');
    if (created.status === 405) {
      created = await internalRequest('GET', '/json/new?about:blank');
    }
    if (created.status >= 200 && created.status < 300) {
      try {
        const target = JSON.parse(created.body);
        if (target && typeof target.id === 'string') {
          usable = [target];
        }
      } catch {
        usable = [];
      }
    }
    if (usable.length === 0) {
      const refreshed = await internalRequest('GET', '/json');
      try {
        const list = JSON.parse(refreshed.body);
        if (Array.isArray(list)) {
          usable = list.filter(
            (t) => t && t.type === 'page' && typeof t.url === 'string' && !t.url.startsWith('data:text/html'),
          );
        }
      } catch {
        usable = [];
      }
    }
    return rewriteBodyHost(JSON.stringify(usable), incomingHost);
  });
}

const server = http.createServer(async (req, res) => {
  if (req.url === '/healthz') {
    const ready = await checkChromeReady();
    res.writeHead(ready ? 200 : 503, { 'Content-Type': 'text/plain' });
    res.end(ready ? 'ok\n' : 'starting\n');
    return;
  }

  const incomingHost = req.headers.host || `127.0.0.1:${PUBLIC_PORT}`;
  const fwdHeaders = { ...req.headers, host: `127.0.0.1:${INTERNAL_PORT}` };
  delete fwdHeaders['accept-encoding'];

  const proxyReq = http.request(
    {
      hostname: '127.0.0.1',
      port: INTERNAL_PORT,
      path: req.url,
      method: req.method,
      headers: fwdHeaders,
    },
    (proxyRes) => {
      const chunks = [];
      proxyRes.on('data', (chunk) => chunks.push(chunk));
      proxyRes.on('end', async () => {
        try {
          const rawText = Buffer.concat(chunks).toString('utf8');
          const urlPath = (req.url || '').split('?')[0];
          const isJsonList = req.method === 'GET' && (urlPath === '/json' || urlPath === '/json/list');
          const rewritten = isJsonList
            ? await ensureFreshTargetAndFilter(rawText, incomingHost)
            : rewriteBodyHost(rawText, incomingHost);
          const outHeaders = { ...proxyRes.headers };
          delete outHeaders['content-length'];
          outHeaders['content-length'] = Buffer.byteLength(rewritten, 'utf8');
          res.writeHead(proxyRes.statusCode || 502, outHeaders);
          res.end(rewritten);
        } catch (err) {
          if (!res.headersSent) {
            res.writeHead(502, { 'Content-Type': 'text/plain' });
          }
          res.end(`CDP proxy error: ${err.message}`);
        }
      });
    },
  );

  proxyReq.on('error', (err) => {
    if (!res.headersSent) {
      res.writeHead(502, { 'Content-Type': 'text/plain' });
    }
    res.end(`CDP proxy error: ${err.message}`);
  });
  req.pipe(proxyReq);
});

server.on('upgrade', (req, clientSocket, head) => {
  const upstream = net.connect(INTERNAL_PORT, '127.0.0.1', () => {
    const rawHeaders = [`${req.method} ${req.url} HTTP/${req.httpVersion}`];
    for (let i = 0; i < req.rawHeaders.length; i += 2) {
      const key = req.rawHeaders[i];
      const val = key.toLowerCase() === 'host' ? `127.0.0.1:${INTERNAL_PORT}` : req.rawHeaders[i + 1];
      rawHeaders.push(`${key}: ${val}`);
    }
    rawHeaders.push('', '');
    upstream.write(rawHeaders.join('\r\n'));
    if (head && head.length > 0) upstream.write(head);
    clientSocket.pipe(upstream);
    upstream.pipe(clientSocket);
  });

  upstream.on('error', () => clientSocket.destroy());
  clientSocket.on('error', () => upstream.destroy());
});

for (const sig of ['SIGTERM', 'SIGINT']) {
  process.on(sig, () => {
    chromeProc.kill('SIGTERM');
    server.close(() => process.exit(0));
  });
}

server.listen(PUBLIC_PORT, '0.0.0.0', () => {
  console.log(`[chrome_cdp_proxy] Proxy CDP activo en 0.0.0.0:${PUBLIC_PORT} -> 127.0.0.1:${INTERNAL_PORT}`);
});
