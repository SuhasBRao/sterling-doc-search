import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CLI_SRC_DIR = process.env.STERLING_CLI_SRC || path.resolve(HERE, '..', '..', '..', 'src');

interface PendingReq {
  resolve: (val: unknown) => void;
  reject: (err: Error) => void;
}

class PythonBridgeClient {
  private proc: ChildProcessWithoutNullStreams | null = null;
  private nextId = 1;
  private pending = new Map<number, PendingReq>();
  private currentDocsRoot: string | null = null;
  private searchInFlight = false;
  private queuedSearch: {
    payload: Record<string, unknown>;
    resolve: (v: unknown) => void;
    reject: (e: Error) => void;
  } | null = null;

  private ensureWorker(): ChildProcessWithoutNullStreams {
    if (this.proc && !this.proc.killed) {
      return this.proc;
    }

    const pythonBin = process.env.STERLING_PYTHON || 'python';
    const child = spawn(pythonBin, ['-u', '-m', 'sterling_doc_search.web_bridge'], {
      env: {
        ...process.env,
        PYTHONPATH: CLI_SRC_DIR,
        PYTHONIOENCODING: 'utf-8',
      },
      stdio: ['pipe', 'pipe', 'pipe'],
    });

    const rl = readline.createInterface({ input: child.stdout });
    rl.on('line', (line) => {
      if (!line.trim()) return;
      try {
        const msg = JSON.parse(line) as {
          id: number;
          ok: boolean;
          result?: unknown;
          error?: string;
        };
        const p = this.pending.get(msg.id);
        if (!p) return;
        this.pending.delete(msg.id);
        if (msg.ok) {
          p.resolve(msg.result);
        } else {
          p.reject(new Error(msg.error || 'Python bridge error'));
        }
      } catch {
        // ignore non-JSON stdout
      }
    });

    child.on('exit', () => {
      this.proc = null;
      for (const [, p] of this.pending) {
        p.reject(new Error('Python bridge process exited'));
      }
      this.pending.clear();
    });

    this.proc = child;
    return child;
  }

  async call<T>(op: string, payload: Record<string, unknown> = {}): Promise<T> {
    const child = this.ensureWorker();
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, {
        resolve: (v) => resolve(v as T),
        reject,
      });
      child.stdin.write(`${JSON.stringify({ id, op, ...payload })}\n`);
    });
  }

  async status() {
    const res = await this.call<{
      available: boolean;
      docsRoot: string;
      dbPath: string;
      version: string | null;
      totalDocs: number;
      scopes: string[];
      kinds: string[];
      slashCommands: Array<{ name: string; usage: string; description: string }>;
      systemOneConfigured: boolean;
    }>('status');
    if (res.docsRoot) this.currentDocsRoot = res.docsRoot;
    return res;
  }

  async configure(docsRoot?: string, version?: string, dbPath?: string) {
    const res = await this.call<{
      available: boolean;
      docsRoot: string;
      dbPath: string;
      version: string | null;
      totalDocs?: number;
      error?: string;
    }>('configure', { docsRoot, version, dbPath });
    if (res.available && res.docsRoot) {
      this.currentDocsRoot = res.docsRoot;
    }
    return res;
  }

  async search(params: {
    query: string;
    scope?: string;
    kinds?: string[];
    explicitKinds?: boolean;
    limit?: number;
    useSystemOne?: boolean;
  }) {
    if (!this.searchInFlight) {
      this.searchInFlight = true;
      try {
        return await this.call('search', params);
      } finally {
        this.searchInFlight = false;
        const next = this.queuedSearch;
        this.queuedSearch = null;
        if (next) {
          this.search(next.payload as typeof params).then(next.resolve, next.reject);
        }
      }
    }

    // Coalesce superseded in-flight searches so rapid typing never builds a Python backlog
    if (this.queuedSearch) {
      this.queuedSearch.resolve({
        query: params.query,
        results: [],
        superseded: true,
        latencyMs: 0,
      });
    }
    return new Promise((resolve, reject) => {
      this.queuedSearch = { payload: params, resolve, reject };
    });
  }

  async detail(docPath: string) {
    return this.call('detail', { path: docPath });
  }

  async readRawFile(relPath: string): Promise<{ content: string; contentType: string } | null> {
    if (!this.currentDocsRoot) {
      await this.status();
    }
    if (!this.currentDocsRoot) return null;
    const baseRel = relPath.split('#')[0];
    const resolvedRoot = path.resolve(this.currentDocsRoot);
    const target = path.resolve(resolvedRoot, baseRel);
    if (!target.startsWith(resolvedRoot)) return null;
    try {
      const content = await fs.readFile(target, 'utf8');
      const ext = path.extname(target).toLowerCase();
      const contentType =
        ext === '.html' || ext === '.htm'
          ? 'text/html; charset=utf-8'
          : ext === '.xml' || ext === '.xsd'
            ? 'application/xml; charset=utf-8'
            : ext === '.json'
              ? 'application/json; charset=utf-8'
              : ext === '.css'
                ? 'text/css; charset=utf-8'
                : 'text/plain; charset=utf-8';
      return { content, contentType };
    } catch {
      return null;
    }
  }
}

export const pythonBridge = new PythonBridgeClient();
