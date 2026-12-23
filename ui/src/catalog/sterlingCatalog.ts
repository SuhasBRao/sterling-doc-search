import { defineCatalog } from '@json-render/core';
import { schema } from '@json-render/react/schema';
import { z } from 'zod';

const XmlArtifactSchema = z.object({
  kind: z.enum(['input', 'output', 'error']),
  schemaHtmlPath: z.string().nullable(),
  xmlPath: z.string().nullable(),
  xmlContent: z.string().nullable(),
  xsdPath: z.string().nullable(),
  dtdPath: z.string().nullable(),
  dtdContent: z.string().nullable(),
  schemaSummary: z.string().nullable(),
});

export const sterlingCatalog = defineCatalog(schema, {
  components: {
    Stack: {
      props: z.object({
        direction: z.enum(['row', 'column']).optional(),
        gap: z.enum(['sm', 'md', 'lg']).optional(),
      }),
      slots: ['default'],
      description: 'Layout stack for documentation sections.',
    },
    DocHeader: {
      props: z.object({
        name: z.string(),
        subtitle: z.string(),
        kindLabel: z.string(),
        deprecated: z.boolean(),
        relativePath: z.string(),
        canOpenRaw: z.boolean().optional(),
      }),
      description: 'Document title, package/path subtitle, kind tag, deprecation status, and original doc link.',
    },
    DeprecationBanner: {
      props: z.object({
        note: z.string(),
        replacementName: z.string().nullable().optional(),
        replacementPath: z.string().nullable().optional(),
      }),
      description: 'Amber deprecation notice with direct jump to replacement API.',
    },
    DocSummary: {
      props: z.object({
        description: z.string(),
      }),
      description: 'Documentation description.',
    },
    XmlReferencePanel: {
      props: z.object({
        activeTab: z.enum(['input', 'output', 'error']),
        input: XmlArtifactSchema.nullable(),
        output: XmlArtifactSchema.nullable(),
        error: XmlArtifactSchema.nullable(),
        canOpenRaw: z.boolean().optional(),
      }),
      description:
        'Dynamic Input/Output/Error XML & schema reference panel. Only renders tabs that actually exist.',
    },
    SchemaCodeBlock: {
      props: z.object({
        path: z.string(),
        content: z.string(),
        canOpenRaw: z.boolean().optional(),
      }),
      description: 'Raw schema/XML/XSD/JSON viewer for schema-scoped documents.',
    },
    SourceNote: {
      props: z.object({
        kindLabel: z.string(),
        path: z.string(),
        canOpenRaw: z.boolean().optional(),
      }),
      description: 'Honest source path note for REST, property, or core docs.',
    },
    Separator: {
      props: z.object({
        label: z.string().optional(),
      }),
      description: 'Hairline section divider.',
    },
  },
  actions: {
    selectDoc: {
      params: z.object({
        path: z.string().optional(),
        name: z.string().optional(),
      }),
      description: 'Navigate to another Sterling document (such as a deprecation replacement).',
    },
    switchXmlTab: {
      params: z.object({
        tab: z.enum(['input', 'output', 'error']),
      }),
      description: 'Switch active XML tab.',
    },
    openRawDoc: {
      params: z.object({
        path: z.string(),
      }),
      description: 'Open original local xapidocs file.',
    },
  },
});

export type SterlingCatalog = typeof sterlingCatalog;
