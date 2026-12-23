import type { IncomingMessage, ServerResponse } from 'node:http';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import type { Connect, Plugin } from 'vite';
import { pythonBridge } from './src/server/pythonBridge.ts';

function readJsonBody(req: IncomingMessage): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => {
      raw += String(chunk);
    });
    req.on('end', () => {
      if (!raw.trim()) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(raw) as Record<string, unknown>);
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function sendJson(res: ServerResponse, status: number, data: unknown): void {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json');
  res.end(JSON.stringify(data));
}

function attachXapidocsMiddleware(middlewares: Connect.Server): void {
  middlewares.use('/api/xapidocs/status', async (req, res, next) => {
    if (req.method !== 'GET') return next();
    try {
      const status = await pythonBridge.status();
      sendJson(res, 200, status);
    } catch (err) {
      sendJson(res, 500, {
        available: false,
        error: err instanceof Error ? err.message : 'Python bridge unavailable',
      });
    }
  });

  middlewares.use('/api/xapidocs/configure', async (req, res, next) => {
    if (req.method !== 'POST') return next();
    try {
      const body = await readJsonBody(req);
      const result = await pythonBridge.configure(
        typeof body.docsRoot === 'string' ? body.docsRoot : undefined,
        typeof body.version === 'string' ? body.version : undefined,
        typeof body.dbPath === 'string' ? body.dbPath : undefined,
      );
      sendJson(res, result.available ? 200 : 400, result);
    } catch (err) {
      sendJson(res, 400, { error: err instanceof Error ? err.message : 'Invalid request' });
    }
  });

  middlewares.use('/api/xapidocs/search', async (req, res, next) => {
    if (req.method !== 'POST') return next();
    try {
      const body = await readJsonBody(req);
      const result = await pythonBridge.search({
        query: typeof body.query === 'string' ? body.query : '',
        scope: typeof body.scope === 'string' ? body.scope : 'auto',
        kinds: Array.isArray(body.kinds) ? body.kinds.map(String) : undefined,
        explicitKinds: Boolean(body.explicitKinds),
        limit: typeof body.limit === 'number' ? body.limit : 25,
        useSystemOne: Boolean(body.useSystemOne),
      });
      sendJson(res, 200, result);
    } catch (err) {
      sendJson(res, 500, { error: err instanceof Error ? err.message : 'Search failed' });
    }
  });

  middlewares.use('/api/xapidocs/doc', async (req, res, next) => {
    if (req.method !== 'GET') return next();
    const url = new URL(req.url || '/', 'http://localhost');
    const docPath = url.searchParams.get('path') || url.searchParams.get('id') || '';
    if (!docPath) {
      sendJson(res, 400, { error: 'Missing path parameter' });
      return;
    }
    try {
      const detail = await pythonBridge.detail(docPath);
      if (!detail) {
        sendJson(res, 404, { error: `Document not found: ${docPath}` });
        return;
      }
      sendJson(res, 200, detail);
    } catch (err) {
      sendJson(res, 500, { error: err instanceof Error ? err.message : 'Detail failed' });
    }
  });

  middlewares.use('/api/xapidocs/raw', async (req, res, next) => {
    if (req.method !== 'GET') return next();
    const url = new URL(req.url || '/', 'http://localhost');
    const relPath = url.searchParams.get('path') || '';
    if (!relPath) {
      res.statusCode = 400;
      res.end('Missing path');
      return;
    }
    const file = await pythonBridge.readRawFile(relPath);
    if (!file) {
      res.statusCode = 404;
      res.end('File not found');
      return;
    }
    res.statusCode = 200;
    res.setHeader('Content-Type', file.contentType);
    res.end(file.content);
  });
}

function sterlingXapidocsPlugin(): Plugin {
  return {
    name: 'sterling-xapidocs-middleware',
    configureServer(server) {
      attachXapidocsMiddleware(server.middlewares);
    },
    configurePreviewServer(server) {
      attachXapidocsMiddleware(server.middlewares);
    },
  };
}

export default defineConfig({
  plugins: [react(), sterlingXapidocsPlugin()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/__tests__/setup.ts'],
  },
});
