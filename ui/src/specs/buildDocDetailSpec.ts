import type { Spec, StateModel } from '@json-render/core';
import type { XmlArtifactContent } from '../docs/xapidocsParser';
import type { XmlTabKind } from '../docs/searchEngine';

export interface UnifiedDocDetail {
  doc: {
    id: string;
    kind: string;
    apiScope: string;
    packageName: string;
    identifier: string;
    title: string;
    path: string;
    description: string;
    deprecated: boolean;
    deprecationNote: string | null;
    replacementName: string | null;
    replacementPath: string | null;
    schemaContent: string | null;
  };
  artifacts: {
    input: XmlArtifactContent | null;
    output: XmlArtifactContent | null;
    error: XmlArtifactContent | null;
  };
}

export function formatKindLabel(kind: string, apiScope: string): string {
  if (kind === 'api') {
    if (apiScope === 'oob') return 'OOB API';
    if (apiScope === 'ue') return 'User Exit';
    if (apiScope === 'schema') return 'Schema';
    return 'API';
  }
  if (kind === 'rest') return 'REST';
  if (kind === 'property') return 'Property';
  if (kind === 'core') return 'Core';
  return kind;
}

export function pickInitialXmlTab(
  detail: UnifiedDocDetail,
  preferredTab: XmlTabKind | null,
): XmlTabKind {
  if (preferredTab && detail.artifacts[preferredTab]) {
    return preferredTab;
  }
  if (detail.artifacts.input) return 'input';
  if (detail.artifacts.output) return 'output';
  if (detail.artifacts.error) return 'error';
  return 'input';
}

export function buildDocInitialState(
  detail: UnifiedDocDetail,
  preferredTab: XmlTabKind | null,
): StateModel {
  return {
    docId: detail.doc.id,
    activeTab: pickInitialXmlTab(detail, preferredTab),
  };
}

export function buildDocDetailSpec(detail: UnifiedDocDetail, canOpenRaw: boolean): Spec {
  const { doc, artifacts } = detail;
  const kindLabel = formatKindLabel(doc.kind, doc.apiScope);
  const subtitle = doc.packageName || doc.path;

  const children: string[] = ['doc-header'];
  const elements: Spec['elements'] = {
    'doc-header': {
      type: 'DocHeader',
      props: {
        name: doc.identifier || doc.title,
        subtitle,
        kindLabel,
        deprecated: doc.deprecated,
        relativePath: doc.path,
        canOpenRaw,
      },
    },
  };

  if (doc.deprecated) {
    children.push('doc-deprecation');
    elements['doc-deprecation'] = {
      type: 'DeprecationBanner',
      props: {
        note:
          doc.deprecationNote ||
          (doc.replacementName
            ? `Replaced by ${doc.replacementName}.`
            : 'This API is marked deprecated in Sterling OMS Javadocs.'),
        replacementName: doc.replacementName,
        replacementPath: doc.replacementPath,
      },
    };
  }

  children.push('doc-summary');
  elements['doc-summary'] = {
    type: 'DocSummary',
    props: {
      description: doc.description,
    },
  };

  const isApiJavadoc =
    doc.kind === 'api' && (doc.apiScope === 'oob' || doc.apiScope === 'ue' || doc.apiScope === 'other');

  if (isApiJavadoc) {
    children.push('doc-xml-panel');
    elements['doc-xml-panel'] = {
      type: 'XmlReferencePanel',
      props: {
        activeTab: { $state: '/activeTab' },
        input: artifacts.input,
        output: artifacts.output,
        error: artifacts.error,
        canOpenRaw,
      },
    };
  } else if (doc.kind === 'api' && doc.apiScope === 'schema') {
    if (artifacts.input?.xmlContent) {
      children.push('doc-xml-panel');
      elements['doc-xml-panel'] = {
        type: 'XmlReferencePanel',
        props: {
          activeTab: 'input',
          input: artifacts.input,
          output: null,
          error: null,
          canOpenRaw,
        },
      };
    } else if (doc.schemaContent && !doc.path.endsWith('.html')) {
      children.push('doc-schema-block');
      elements['doc-schema-block'] = {
        type: 'SchemaCodeBlock',
        props: {
          path: doc.path,
          content: doc.schemaContent,
          canOpenRaw,
        },
      };
    } else {
      children.push('doc-source-note');
      elements['doc-source-note'] = {
        type: 'SourceNote',
        props: {
          kindLabel,
          path: doc.path,
          canOpenRaw,
        },
      };
    }
  } else {
    // REST, Property, Core: honest source path + open original link, no fake XML tabs
    children.push('doc-source-note');
    elements['doc-source-note'] = {
      type: 'SourceNote',
      props: {
        kindLabel,
        path: doc.path,
        canOpenRaw,
      },
    };
  }

  elements['doc-root'] = {
    type: 'Stack',
    props: {
      direction: 'column',
      gap: 'md',
    },
    children,
  };

  return {
    root: 'doc-root',
    elements,
  };
}
