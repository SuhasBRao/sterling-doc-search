import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActionProvider,
  Renderer,
  StateProvider,
  VisibilityProvider,
  createStateStore,
  type StateModel,
} from '@json-render/react';
import type { XapiDocEntry } from './docs/xapidocsParser';
import { searchXapiDocs, type XmlTabKind } from './docs/searchEngine';
import {
  indexFileList,
  loadBrowserDocDetail,
  loadCachedIndex,
} from './docs/browserFolderStore';
import { handlers, registry } from './catalog/sterlingRegistry';
import {
  buildDocDetailSpec,
  buildDocInitialState,
  formatKindLabel,
  type UnifiedDocDetail,
} from './specs/buildDocDetailSpec';

type SourceMode = 'cli-sqlite' | 'offline-folder' | 'offline-cache' | 'unavailable';

interface UnifiedMatch {
  id: string;
  kind: string;
  apiScope: string;
  packageName: string;
  identifier: string;
  title: string;
  path: string;
  snippet: string;
  deprecated: boolean;
  deprecationNote: string | null;
  replacementName: string | null;
}

interface ScopePreset {
  id: string;
  label: string;
  scope: string;
  kinds?: string[];
  explicitKinds: boolean;
}

const SCOPE_PRESETS: ScopePreset[] = [
  { id: 'auto', label: 'Auto', scope: 'auto', explicitKinds: false },
  { id: 'oob', label: 'OOB API', scope: 'oob', kinds: ['api'], explicitKinds: true },
  { id: 'ue', label: 'User Exit', scope: 'ue', kinds: ['api'], explicitKinds: true },
  { id: 'property', label: 'Property', scope: 'auto', kinds: ['property'], explicitKinds: true },
  { id: 'rest', label: 'REST', scope: 'auto', kinds: ['rest'], explicitKinds: true },
  { id: 'schema', label: 'Schema', scope: 'schema', kinds: ['api'], explicitKinds: true },
  { id: 'all', label: 'All', scope: 'all', kinds: ['api', 'rest', 'property', 'core'], explicitKinds: true },
];

interface SlashCmd {
  name: string;
  usage: string;
  description: string;
}

interface StatusInfo {
  mode: SourceMode;
  docsRoot: string;
  version: string;
  totalDocs: number;
  systemOneConfigured: boolean;
  slashCommands: SlashCmd[];
  error?: string;
}

export function App() {
  const searchInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  const [query, setQuery] = useState('');
  const [presetId, setPresetId] = useState<string>('auto');
  const [status, setStatus] = useState<StatusInfo>({
    mode: 'unavailable',
    docsRoot: 'Connecting to local SQLite index...',
    version: '',
    totalDocs: 0,
    systemOneConfigured: false,
    slashCommands: [],
  });
  const [showToolkitConfig, setShowToolkitConfig] = useState(false);
  const [customPathInput, setCustomPathInput] = useState('');
  const [customVersionInput, setCustomVersionInput] = useState('');
  const [useSystemOne, setUseSystemOne] = useState(false);

  // Offline folder fallback state
  const [browserEntries, setBrowserEntries] = useState<XapiDocEntry[]>([]);
  const [browserFileMap, setBrowserFileMap] = useState<Map<string, File> | null>(null);

  // Search results & selection
  const [matches, setMatches] = useState<UnifiedMatch[]>([]);
  const [preferredTab, setPreferredTab] = useState<XmlTabKind | null>(null);
  const [searchLatencyMs, setSearchLatencyMs] = useState<number>(0);
  const [isSearching, setIsSearching] = useState(false);
  const [scopeUsed, setScopeUsed] = useState<string>('auto');
  const [searchWarning, setSearchWarning] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [explicitSelection, setExplicitSelection] = useState(false);
  const [mobileView, setMobileView] = useState<'list' | 'detail'>('list');

  const searchSeqRef = useRef(0);
  const detailSeqRef = useRef(0);

  // Detail state
  const [detail, setDetail] = useState<UnifiedDocDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const activePreset = useMemo(
    () => SCOPE_PRESETS.find((p) => p.id === presetId) ?? SCOPE_PRESETS[0],
    [presetId],
  );

  // Autofocus search & Ctrl/Cmd+K shortcut
  useEffect(() => {
    searchInputRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // Probe shared Python CLI + SQLite bridge first; fall back to offline IndexedDB cache
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch('/api/xapidocs/status');
        if (res.ok) {
          const data = (await res.json()) as {
            available: boolean;
            docsRoot: string;
            version: string | null;
            totalDocs: number;
            systemOneConfigured: boolean;
            slashCommands?: SlashCmd[];
          };
          if (!cancelled && data.available) {
            setStatus({
              mode: 'cli-sqlite',
              docsRoot: data.docsRoot,
              version: data.version || '',
              totalDocs: data.totalDocs,
              systemOneConfigured: data.systemOneConfigured,
              slashCommands: data.slashCommands || [],
            });
            setCustomPathInput(data.docsRoot);
            setCustomVersionInput(data.version || '');
            return;
          }
        }
      } catch {
        // Offline static mode
      }

      const cached = await loadCachedIndex();
      if (!cancelled && cached && cached.entries.length > 0) {
        setBrowserEntries(cached.entries);
        setStatus({
          mode: 'offline-cache',
          docsRoot: `${cached.folderName} (offline browser cache)`,
          version: '',
          totalDocs: cached.entries.length,
          systemOneConfigured: false,
          slashCommands: [],
        });
        return;
      }

      if (!cancelled) {
        setStatus({
          mode: 'unavailable',
          docsRoot: 'No local index or xapidocs folder loaded',
          version: '',
          totalDocs: 0,
          systemOneConfigured: false,
          slashCommands: [],
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  // Run search via shared Python CLI + SQLite index (or offline browser fallback)
  useEffect(() => {
    const seq = ++searchSeqRef.current;
    const controller = new AbortController();

    const run = async () => {
      if (status.mode === 'cli-sqlite') {
        setIsSearching(true);
        try {
          const res = await fetch('/api/xapidocs/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            signal: controller.signal,
            body: JSON.stringify({
              query,
              scope: activePreset.scope,
              kinds: activePreset.kinds,
              explicitKinds: activePreset.explicitKinds,
              limit: 30,
              useSystemOne,
            }),
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const data = (await res.json()) as {
            results: UnifiedMatch[];
            preferredTab: XmlTabKind | null;
            latencyMs: number;
            scopeUsed?: string;
            warning?: string | null;
            superseded?: boolean;
          };
          if (controller.signal.aborted || seq !== searchSeqRef.current || data.superseded) return;
          setMatches(data.results);
          setPreferredTab(data.preferredTab);
          setSearchLatencyMs(data.latencyMs);
          setScopeUsed(data.scopeUsed || activePreset.scope);
          setSearchWarning(data.warning || null);
          setActiveIndex(0);
          setIsSearching(false);
          if (data.results.length > 0) {
            setSelectedId((prev) => {
              if (explicitSelection && prev && data.results.some((r) => r.id === prev)) {
                return prev;
              }
              return data.results[0].id;
            });
          } else {
            setSelectedId(null);
          }
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          if (seq === searchSeqRef.current) setIsSearching(false);
        }
        return;
      }

      if (browserEntries.length > 0) {
        const res = searchXapiDocs(browserEntries, query, 30);
        if (controller.signal.aborted || seq !== searchSeqRef.current) return;
        const mapped: UnifiedMatch[] = res.results.map((r) => ({
          id: r.entry.id,
          kind: 'api',
          apiScope: 'oob',
          packageName: r.entry.packageName,
          identifier: r.entry.name,
          title: r.entry.name,
          path: r.entry.relativePath,
          snippet: r.entry.summary,
          deprecated: r.entry.deprecated,
          deprecationNote: r.entry.deprecationNote,
          replacementName: r.entry.replacementName,
        }));
        setMatches(mapped);
        setPreferredTab(res.preferredTab);
        setSearchLatencyMs(res.latencyMs);
        setScopeUsed('offline');
        setSearchWarning(null);
        setActiveIndex(0);
        if (mapped.length > 0) {
          setSelectedId((prev) => {
            if (explicitSelection && prev && mapped.some((r) => r.id === prev)) {
              return prev;
            }
            return mapped[0].id;
          });
        } else {
          setSelectedId(null);
        }
      }
    };

    const delay = status.mode === 'cli-sqlite' ? (query.trim() ? 140 : 0) : 10;
    const timer = setTimeout(run, delay);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [query, activePreset, status.mode, browserEntries, useSystemOne, explicitSelection]);

  // Load selected document detail
  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    const seq = ++detailSeqRef.current;
    const controller = new AbortController();
    setLoadingDetail(true);

    (async () => {
      if (status.mode === 'cli-sqlite') {
        try {
          const res = await fetch(`/api/xapidocs/doc?path=${encodeURIComponent(selectedId)}`, {
            signal: controller.signal,
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const data = (await res.json()) as UnifiedDocDetail;
          if (!controller.signal.aborted && seq === detailSeqRef.current) {
            setDetail(data);
            setLoadingDetail(false);
          }
          return;
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          if (seq === detailSeqRef.current) setLoadingDetail(false);
        }
      }

      const entry = browserEntries.find((e) => e.id === selectedId);
      if (entry) {
        if (browserFileMap) {
          const loaded = await loadBrowserDocDetail(browserFileMap, entry);
          if (!controller.signal.aborted && seq === detailSeqRef.current) {
            setDetail({
              doc: {
                id: loaded.entry.id,
                kind: 'api',
                apiScope: 'oob',
                packageName: loaded.entry.packageName,
                identifier: loaded.entry.name,
                title: loaded.entry.name,
                path: loaded.entry.relativePath,
                description: loaded.entry.description,
                deprecated: loaded.entry.deprecated,
                deprecationNote: loaded.entry.deprecationNote,
                replacementName: loaded.entry.replacementName,
                replacementPath: loaded.entry.replacementId,
                schemaContent: null,
              },
              artifacts: loaded.artifacts,
            });
            setLoadingDetail(false);
          }
        } else if (!controller.signal.aborted && seq === detailSeqRef.current) {
          setDetail({
            doc: {
              id: entry.id,
              kind: 'api',
              apiScope: 'oob',
              packageName: entry.packageName,
              identifier: entry.name,
              title: entry.name,
              path: entry.relativePath,
              description: entry.description,
              deprecated: entry.deprecated,
              deprecationNote: entry.deprecationNote,
              replacementName: entry.replacementName,
              replacementPath: entry.replacementId,
              schemaContent: null,
            },
            artifacts: { input: null, output: null, error: null },
          });
          setLoadingDetail(false);
        }
      } else if (seq === detailSeqRef.current) {
        setLoadingDetail(false);
      }
    })();

    return () => {
      controller.abort();
    };
  }, [selectedId, status.mode, browserEntries, browserFileMap]);

  const selectEntry = useCallback((id: string, idx?: number) => {
    setExplicitSelection(true);
    setSelectedId(id);
    if (typeof idx === 'number') setActiveIndex(idx);
    setMobileView('detail');
  }, []);

  const handleFolderPicked = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const indexed = await indexFileList(files);
    setBrowserEntries(indexed.entries);
    setBrowserFileMap(indexed.fileMap);
    setStatus((prev) => ({
      ...prev,
      mode: 'offline-folder',
      docsRoot: `${indexed.folderName} (offline folder)`,
      totalDocs: indexed.entries.length,
      error: undefined,
    }));
    setShowToolkitConfig(false);
  };

  const handleConfigurePath = async () => {
    if (!customPathInput.trim()) return;
    const res = await fetch('/api/xapidocs/configure', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        docsRoot: customPathInput,
        version: customVersionInput.trim() || undefined,
      }),
    });
    const data = (await res.json()) as {
      available: boolean;
      docsRoot: string;
      version: string | null;
      totalDocs?: number;
      error?: string;
    };
    if (data.available) {
      setStatus((prev) => ({
        ...prev,
        mode: 'cli-sqlite',
        docsRoot: data.docsRoot,
        version: data.version || '',
        totalDocs: data.totalDocs ?? prev.totalDocs,
        error: undefined,
      }));
      setShowToolkitConfig(false);
    } else {
      setStatus((prev) => ({
        ...prev,
        error: data.error || 'Unable to load toolkit index at that path',
      }));
    }
  };

  const slashSuggestionsList = useMemo(() => {
    if (!query.startsWith('/') || query.includes(' ')) return [];
    const prefix = query.toLowerCase();
    return status.slashCommands.filter((c) => c.name.startsWith(prefix));
  }, [query, status.slashCommands]);

  const canOpenRaw = status.mode === 'cli-sqlite';
  const spec = useMemo(
    () => (detail ? buildDocDetailSpec(detail, canOpenRaw) : null),
    [detail, canOpenRaw],
  );
  const store = useMemo(
    () => (detail ? createStateStore(buildDocInitialState(detail, preferredTab)) : null),
    [detail, preferredTab],
  );

  const storeRef = useRef(store);
  storeRef.current = store;

  const actionHandlers = useMemo(() => {
    const applyUpdater = (updater: (prev: StateModel) => StateModel) => {
      const s = storeRef.current;
      if (!s) return;
      const next = updater(s.getSnapshot());
      const updates: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(next)) {
        updates[`/${k}`] = v;
      }
      s.update(updates);
    };

    const base = handlers(
      () => applyUpdater,
      () => storeRef.current?.getSnapshot() ?? {},
    );

    return {
      ...base,
      selectDoc: async (params?: Record<string, unknown>) => {
        const targetPath = typeof params?.path === 'string' ? params.path : '';
        const targetName = typeof params?.name === 'string' ? params.name : '';
        if (targetPath) {
          selectEntry(targetPath);
        } else if (targetName) {
          setExplicitSelection(false);
          setQuery(targetName);
        }
      },
      openRawDoc: async (params?: Record<string, unknown>) => {
        const relPath = typeof params?.path === 'string' ? params.path : '';
        if (relPath && status.mode === 'cli-sqlite') {
          const [basePath, frag] = relPath.split('#');
          const url = `/api/xapidocs/raw?path=${encodeURIComponent(basePath)}${frag ? `#${encodeURIComponent(frag)}` : ''}`;
          window.open(url, '_blank', 'noopener');
        }
      },
    };
  }, [selectEntry, status.mode]);

  return (
    <div className="workbench">
      <header className="search-header">
        <div className="search-bar-wrap">
          <input
            ref={searchInputRef}
            type="search"
            className="search-input"
            aria-label="Search Sterling OMS documentation"
            placeholder="Search Sterling APIs, properties, REST, UE, schemas, or /slash commands (e.g. modifying item, /property bulk sender)"
            value={query}
            onChange={(e) => {
              setExplicitSelection(false);
              setQuery(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Tab' && slashSuggestionsList.length > 0) {
                e.preventDefault();
                setQuery(`${slashSuggestionsList[0].name} `);
                return;
              }
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                const nextIdx = Math.min(activeIndex + 1, Math.max(0, matches.length - 1));
                setActiveIndex(nextIdx);
                if (matches[nextIdx]) {
                  setExplicitSelection(true);
                  setSelectedId(matches[nextIdx].id);
                }
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                const prevIdx = Math.max(activeIndex - 1, 0);
                setActiveIndex(prevIdx);
                if (matches[prevIdx]) {
                  setExplicitSelection(true);
                  setSelectedId(matches[prevIdx].id);
                }
              } else if (e.key === 'Enter' && matches[activeIndex]) {
                e.preventDefault();
                selectEntry(matches[activeIndex].id, activeIndex);
              }
            }}
          />
          <kbd className="shortcut-hint" aria-hidden="true">
            Ctrl+K
          </kbd>

          {slashSuggestionsList.length > 0 && (
            <div className="slash-menu" role="listbox" aria-label="Slash commands">
              {slashSuggestionsList.map((cmd) => (
                <button
                  key={cmd.name}
                  type="button"
                  className="slash-item"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setQuery(`${cmd.name} `);
                    searchInputRef.current?.focus();
                  }}
                >
                  <span className="slash-usage">{cmd.usage}</span>
                  <span className="slash-desc">{cmd.description}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="search-meta-bar">
          <div className="scope-pills" role="group" aria-label="Search scope">
            {SCOPE_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className={`scope-pill ${presetId === preset.id ? 'active' : ''}`}
                disabled={status.mode !== 'cli-sqlite' && preset.id !== 'auto'}
                onClick={() => {
                  setExplicitSelection(false);
                  setPresetId(preset.id);
                }}
              >
                {preset.label}
              </button>
            ))}
          </div>

          <div className="search-meta-right">
            <span className="meta-text">
              {status.mode === 'cli-sqlite'
                ? `${status.totalDocs.toLocaleString()} SQLite docs (${scopeUsed})`
                : status.mode === 'offline-folder' || status.mode === 'offline-cache'
                  ? `Offline mode (${status.totalDocs} APIs)`
                  : 'No index loaded'}
            </span>
            {isSearching ? (
              <span className="meta-text">Searching...</span>
            ) : (
              matches.length > 0 && (
                <span className="meta-text">
                  {matches.length} matches ({searchLatencyMs} ms)
                </span>
              )
            )}

            {status.systemOneConfigured && status.mode === 'cli-sqlite' && (
              <label className="systemone-optin">
                <input
                  type="checkbox"
                  checked={useSystemOne}
                  onChange={(e) => setUseSystemOne(e.target.checked)}
                />
                <span>Use System One</span>
              </label>
            )}

            <button
              type="button"
              className="btn-link"
              onClick={() => folderInputRef.current?.click()}
            >
              Offline folder
            </button>
            <input
              ref={folderInputRef}
              type="file"
              webkitdirectory=""
              multiple
              hidden
              onChange={(e) => handleFolderPicked(e.target.files)}
            />

            <button
              type="button"
              className="btn-link"
              onClick={() => setShowToolkitConfig((v) => !v)}
            >
              {showToolkitConfig ? 'Hide toolkit' : 'Toolkit & fix-pack'}
            </button>
          </div>
        </div>

        {searchWarning && (
          <div className="warning-banner" role="status">
            {searchWarning}
          </div>
        )}

        {showToolkitConfig && (
          <div className="toolkit-drawer">
            <label className="toolkit-label" htmlFor="xapidocs-path-input">
              Local read-only xapidocs directory and optional fix-pack version
            </label>
            <div className="toolkit-row">
              <input
                id="xapidocs-path-input"
                type="text"
                className="toolkit-input"
                value={customPathInput}
                onChange={(e) => setCustomPathInput(e.target.value)}
                placeholder="\\wsl.localhost\Ubuntu-24.04\home\...\xapidocs"
              />
              <input
                type="text"
                className="toolkit-version-input"
                aria-label="Fix-pack version"
                value={customVersionInput}
                onChange={(e) => setCustomVersionInput(e.target.value)}
                placeholder="Version (optional)"
              />
              <button type="button" className="btn-primary" onClick={handleConfigurePath}>
                Apply
              </button>
            </div>
            {status.error && <p className="toolkit-error">{status.error}</p>}
          </div>
        )}
      </header>

      <main className={`split-pane ${mobileView === 'detail' ? 'mobile-detail' : 'mobile-list'}`}>
        <section className="matches-pane" aria-label="Matching documents">
          {matches.length === 0 ? (
            <div className="empty-state">
              {status.mode === 'unavailable'
                ? 'Select a local xapidocs folder or configure the toolkit path above.'
                : 'No matching documents found. Try another term, scope, or /slash command.'}
            </div>
          ) : (
            <ul className="matches-list" role="listbox" aria-label="Search results">
              {matches.map((item, idx) => {
                const isSelected = item.id === selectedId;
                const kindLabel = formatKindLabel(item.kind, item.apiScope);
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      className={`match-row ${isSelected ? 'selected' : ''}`}
                      onClick={() => selectEntry(item.id, idx)}
                    >
                      <div className="match-row-top">
                        <span className="match-name">{item.identifier || item.title}</span>
                        <div className="match-tags">
                          <span className="status-tag status-tag--kind">{kindLabel}</span>
                          {item.deprecated && (
                            <span className="status-tag status-tag--deprecated">Deprecated</span>
                          )}
                        </div>
                      </div>
                      <div className="match-package">{item.packageName || item.path}</div>
                      {item.snippet && <div className="match-summary">{item.snippet}</div>}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="detail-pane" aria-label="Document detail">
          <div className="mobile-back-bar">
            <button
              type="button"
              className="btn-secondary btn-sm"
              onClick={() => setMobileView('list')}
            >
              Back to matches
            </button>
          </div>

          {loadingDetail ? (
            <div className="empty-state">Loading document...</div>
          ) : spec && store ? (
            <StateProvider store={store}>
              <VisibilityProvider>
                <ActionProvider handlers={actionHandlers}>
                  <Renderer spec={spec} registry={registry} />
                </ActionProvider>
              </VisibilityProvider>
            </StateProvider>
          ) : (
            <div className="empty-state">
              Select a document from the left list to inspect its details and XML references.
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

export default App;
