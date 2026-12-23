import { useState } from 'react';
import { defineRegistry, useAction } from '@json-render/react';
import { sterlingCatalog } from './sterlingCatalog';
import type { XmlArtifactContent } from '../docs/xapidocsParser';

export const { registry, handlers } = defineRegistry(sterlingCatalog, {
  components: {
    Stack: ({ props, children }) => (
      <div className={`doc-stack doc-stack--${props.direction ?? 'column'} doc-gap--${props.gap ?? 'md'}`}>
        {children}
      </div>
    ),

    DocHeader: ({ props }) => {
      const { execute } = useAction({
        action: 'openRawDoc',
        params: { path: props.relativePath },
      });

      return (
        <header className="doc-header">
          <div className="doc-header-main">
            <div className="doc-title-row">
              <h2 className="doc-title">{props.name}</h2>
              <span className="status-tag status-tag--kind">{props.kindLabel}</span>
              {props.deprecated && (
                <span className="status-tag status-tag--deprecated">Deprecated</span>
              )}
            </div>
            <div className="doc-package">{props.subtitle}</div>
          </div>
          {props.canOpenRaw && (
            <button
              type="button"
              className="btn-secondary btn-sm"
              onClick={() => execute()}
              title={props.relativePath}
            >
              Open original doc
            </button>
          )}
        </header>
      );
    },

    DeprecationBanner: ({ props }) => {
      const { execute } = useAction({
        action: 'selectDoc',
        params: {
          path: props.replacementPath || undefined,
          name: props.replacementName || undefined,
        },
      });

      return (
        <div className="deprecation-banner" role="note">
          <div className="deprecation-content">
            <strong className="deprecation-title">Deprecated API</strong>
            <p className="deprecation-note">{props.note}</p>
          </div>
          {(props.replacementPath || props.replacementName) && (
            <button type="button" className="btn-amber" onClick={() => execute()}>
              Open {props.replacementName || 'replacement'}
            </button>
          )}
        </div>
      );
    },

    DocSummary: ({ props }) => (
      <div className="doc-summary">
        <p className="doc-description">{props.description || 'No description available.'}</p>
      </div>
    ),

    XmlReferencePanel: ({ props }) => {
      const [showDtd, setShowDtd] = useState(false);

      const tabs: Array<{ key: 'input' | 'output' | 'error'; label: string; artifact: XmlArtifactContent | null }> = [];
      if (props.input) tabs.push({ key: 'input', label: 'Input XML', artifact: props.input as XmlArtifactContent });
      if (props.output) tabs.push({ key: 'output', label: 'Output XML', artifact: props.output as XmlArtifactContent });
      if (props.error) tabs.push({ key: 'error', label: 'Error XML', artifact: props.error as XmlArtifactContent });

      const activeArtifact =
        tabs.find((t) => t.key === props.activeTab)?.artifact ?? tabs[0]?.artifact ?? null;

      return (
        <section className="xml-panel" aria-label="XML and schema references">
          <div className="xml-panel-bar">
            <div className="xml-tabs" role="tablist">
              {tabs.map((tab) => (
                <XmlTabButton
                  key={tab.key}
                  tabKey={tab.key}
                  label={tab.label}
                  isActive={activeArtifact?.kind === tab.key}
                  onBeforeSwitch={() => setShowDtd(false)}
                />
              ))}
            </div>

            {!props.output && (
              <span className="xml-null-note">No Output XML (returns null)</span>
            )}
          </div>

          {!activeArtifact ? (
            <p className="empty-xml">No Input, Output, or Error XML links found in this Javadoc.</p>
          ) : (
            <div className="xml-artifact-body">
              <div className="xml-meta-bar">
                <div className="xml-source-badges">
                  {activeArtifact.xmlContent ? (
                    <span className="source-chip source-chip--xml">
                      Actual XML sample: <code>{activeArtifact.xmlPath}</code>
                    </span>
                  ) : (
                    <span className="source-chip source-chip--schema">
                      Schema reference only (no standalone XML sample linked)
                    </span>
                  )}
                </div>

                <div className="xml-actions">
                  {activeArtifact.xmlContent && (
                    <CopyButton text={activeArtifact.xmlContent} label="Copy XML" />
                  )}
                  {activeArtifact.dtdContent && (
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      onClick={() => setShowDtd((v) => !v)}
                    >
                      {showDtd ? 'Hide DTD' : 'View DTD'}
                    </button>
                  )}
                  {props.canOpenRaw && activeArtifact.schemaHtmlPath && (
                    <OpenRawButton path={activeArtifact.schemaHtmlPath} label="Open schema HTML" />
                  )}
                  {props.canOpenRaw && activeArtifact.xsdPath && (
                    <OpenRawButton path={activeArtifact.xsdPath} label="Open XSD" />
                  )}
                </div>
              </div>

              {showDtd && activeArtifact.dtdContent ? (
                <pre className="xml-code" aria-label="DTD content">
                  {activeArtifact.dtdContent}
                </pre>
              ) : activeArtifact.xmlContent ? (
                <pre className="xml-code" aria-label="XML content">
                  {activeArtifact.xmlContent}
                </pre>
              ) : (
                <div className="schema-only-box">
                  <p className="schema-only-text">
                    {activeArtifact.schemaSummary ||
                      'This API links to an XSD/HTML schema reference without a standalone sample XML file.'}
                  </p>
                  {activeArtifact.schemaHtmlPath && (
                    <div className="schema-path-line">
                      Schema reference: <code>{activeArtifact.schemaHtmlPath}</code>
                    </div>
                  )}
                  {activeArtifact.dtdPath && (
                    <div className="schema-path-line">
                      DTD: <code>{activeArtifact.dtdPath}</code>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </section>
      );
    },

    SchemaCodeBlock: ({ props }) => (
      <section className="xml-panel" aria-label="Schema source">
        <div className="xml-artifact-body">
          <div className="xml-meta-bar">
            <span className="source-chip source-chip--xml">
              Schema file: <code>{props.path}</code>
            </span>
            <div className="xml-actions">
              <CopyButton text={props.content} label="Copy schema" />
              {props.canOpenRaw && <OpenRawButton path={props.path} label="Open raw file" />}
            </div>
          </div>
          <pre className="xml-code" aria-label="Schema content">
            {props.content}
          </pre>
        </div>
      </section>
    ),

    SourceNote: ({ props }) => (
      <div className="schema-only-box">
        <div className="schema-path-line">
          Document kind: <strong>{props.kindLabel}</strong>
        </div>
        <div className="schema-path-line">
          Source path: <code>{props.path}</code>
        </div>
      </div>
    ),

    Separator: ({ props }) => (
      <div className="doc-separator">
        <span className="doc-separator-line" />
        {props.label && <span className="doc-separator-label">{props.label}</span>}
        <span className="doc-separator-line" />
      </div>
    ),
  },

  actions: {
    selectDoc: async () => {},
    switchXmlTab: async (params, setState) => {
      if (!params?.tab) return;
      setState((prev) => ({
        ...prev,
        activeTab: params.tab,
      }));
    },
    openRawDoc: async () => {},
  },
});

function XmlTabButton({
  tabKey,
  label,
  isActive,
  onBeforeSwitch,
}: {
  tabKey: 'input' | 'output' | 'error';
  label: string;
  isActive: boolean;
  onBeforeSwitch: () => void;
}) {
  const { execute } = useAction({
    action: 'switchXmlTab',
    params: { tab: tabKey },
  });
  return (
    <button
      type="button"
      role="tab"
      aria-selected={isActive}
      className={`xml-tab ${isActive ? 'active' : ''}`}
      onClick={() => {
        onBeforeSwitch();
        execute();
      }}
    >
      {label}
    </button>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn-secondary btn-sm"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 1600);
        } catch {
          // ignore clipboard permission errors
        }
      }}
    >
      {copied ? 'Copied' : label}
    </button>
  );
}

function OpenRawButton({ path, label }: { path: string; label: string }) {
  const { execute } = useAction({
    action: 'openRawDoc',
    params: { path },
  });
  return (
    <button type="button" className="btn-secondary btn-sm" onClick={() => execute()}>
      {label}
    </button>
  );
}
