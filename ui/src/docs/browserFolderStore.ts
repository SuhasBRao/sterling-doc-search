import {
  parseJavadocHtml,
  parseSchemaHtmlLinks,
  type XapiDocDetail,
  type XapiDocEntry,
  type XmlArtifactContent,
  type XmlLinkRef,
} from './xapidocsParser';

const DB_NAME = 'sterling-xapidocs-cache';
const STORE_NAME = 'indexes';
const CACHE_KEY = 'active-folder-index';

export interface CachedFolderIndex {
  folderName: string;
  indexedAt: string;
  entries: XapiDocEntry[];
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      if (!req.result.objectStoreNames.contains(STORE_NAME)) {
        req.result.createObjectStore(STORE_NAME);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function loadCachedIndex(): Promise<CachedFolderIndex | null> {
  if (typeof indexedDB === 'undefined') return null;
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const req = tx.objectStore(STORE_NAME).get(CACHE_KEY);
      req.onsuccess = () => resolve((req.result as CachedFolderIndex) ?? null);
      req.onerror = () => reject(req.error);
    });
  } catch {
    return null;
  }
}

export async function saveCachedIndex(data: CachedFolderIndex): Promise<void> {
  if (typeof indexedDB === 'undefined') return;
  try {
    const db = await openDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      const req = tx.objectStore(STORE_NAME).put(data, CACHE_KEY);
      req.onsuccess = () => resolve();
      req.onerror = () => reject(req.error);
    });
  } catch {
    // ignore storage quota errors
  }
}

export async function indexFileList(files: FileList | File[]): Promise<{
  folderName: string;
  entries: XapiDocEntry[];
  fileMap: Map<string, File>;
}> {
  const fileMap = new Map<string, File>();
  const entries: XapiDocEntry[] = [];
  let folderName = 'xapidocs';

  const arr = Array.from(files);
  for (const file of arr) {
    const rawRel = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
    const norm = rawRel.replace(/\\/g, '/');
    if (norm.includes('/')) {
      folderName = norm.split('/')[0];
    }
    const idx = norm.indexOf('api_javadocs/');
    const canonical = idx >= 0 ? norm.slice(idx) : norm;
    fileMap.set(canonical, file);

    if (
      canonical.startsWith('api_javadocs/com/yantra/api/') &&
      canonical.endsWith('.html') &&
      !canonical.endsWith('package-summary.html') &&
      !canonical.endsWith('package-tree.html') &&
      !canonical.endsWith('package-use.html') &&
      !canonical.includes('/class-use/')
    ) {
      const html = await file.text();
      const parsed = parseJavadocHtml(html, canonical);
      if (parsed) entries.push(parsed);
    }
  }

  entries.sort((a, b) => a.name.localeCompare(b.name));
  await saveCachedIndex({
    folderName,
    indexedAt: new Date().toISOString(),
    entries,
  });

  return { folderName, entries, fileMap };
}

async function resolveBrowserArtifact(
  fileMap: Map<string, File>,
  kind: 'input' | 'output' | 'error',
  ref: XmlLinkRef | null,
): Promise<XmlArtifactContent | null> {
  if (!ref) return null;

  let xmlPath = ref.xmlPath;
  let xsdPath = ref.xsdPath;
  let dtdPath = ref.dtdPath;
  let schemaSummary: string | null = null;

  if (ref.schemaHtmlPath && fileMap.has(ref.schemaHtmlPath)) {
    const schemaHtml = await fileMap.get(ref.schemaHtmlPath)!.text();
    const parsed = parseSchemaHtmlLinks(schemaHtml, ref.schemaHtmlPath);
    xmlPath = parsed.xmlPath ?? xmlPath;
    xsdPath = parsed.xsdPath ?? xsdPath;
    dtdPath = parsed.dtdPath ?? dtdPath;
    schemaSummary = parsed.schemaSummary;
  }

  const xmlContent = xmlPath && fileMap.has(xmlPath) ? await fileMap.get(xmlPath)!.text() : null;
  const dtdContent = dtdPath && fileMap.has(dtdPath) ? await fileMap.get(dtdPath)!.text() : null;

  return {
    kind,
    schemaHtmlPath: ref.schemaHtmlPath,
    xmlPath,
    xmlContent,
    xsdPath,
    dtdPath,
    dtdContent,
    schemaSummary,
  };
}

export async function loadBrowserDocDetail(
  fileMap: Map<string, File>,
  entry: XapiDocEntry,
): Promise<XapiDocDetail> {
  const [input, output, error] = await Promise.all([
    resolveBrowserArtifact(fileMap, 'input', entry.links.input),
    resolveBrowserArtifact(fileMap, 'output', entry.links.output),
    resolveBrowserArtifact(fileMap, 'error', entry.links.error),
  ]);

  return {
    entry,
    artifacts: { input, output, error },
  };
}
