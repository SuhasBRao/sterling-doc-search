export interface XmlLinkRef {
  label: string;
  schemaHtmlPath: string | null;
  xmlPath: string | null;
  xsdPath: string | null;
  dtdPath: string | null;
}

export interface XapiDocEntry {
  id: string;
  name: string;
  packageName: string;
  relativePath: string;
  summary: string;
  description: string;
  deprecated: boolean;
  deprecationNote: string | null;
  replacementName: string | null;
  replacementId: string | null;
  links: {
    input: XmlLinkRef | null;
    output: XmlLinkRef | null;
    error: XmlLinkRef | null;
  };
}

export interface XmlArtifactContent {
  kind: 'input' | 'output' | 'error';
  schemaHtmlPath: string | null;
  xmlPath: string | null;
  xmlContent: string | null;
  xsdPath: string | null;
  dtdPath: string | null;
  dtdContent: string | null;
  schemaSummary: string | null;
}

export interface XapiDocDetail {
  entry: XapiDocEntry;
  artifacts: {
    input: XmlArtifactContent | null;
    output: XmlArtifactContent | null;
    error: XmlArtifactContent | null;
  };
}

function decodeHtmlEntities(text: string): string {
  return text
    .replace(/&nbsp;/gi, ' ')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&amp;/gi, '&')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/\s+/g, ' ')
    .trim();
}

function stripTags(html: string): string {
  return decodeHtmlEntities(html.replace(/<[^>]+>/g, ' '));
}

export function resolveRelativeDocPath(fromRelativePath: string, href: string): string | null {
  if (!href || href.startsWith('http://') || href.startsWith('https://') || href.startsWith('#')) {
    return null;
  }
  const cleanHref = href.split('#')[0].split('?')[0].trim();
  if (!cleanHref) return null;

  const baseParts = fromRelativePath.replace(/\\/g, '/').split('/');
  baseParts.pop();

  for (const segment of cleanHref.split('/')) {
    if (!segment || segment === '.') continue;
    if (segment === '..') {
      if (baseParts.length > 0) baseParts.pop();
    } else {
      baseParts.push(segment);
    }
  }
  return baseParts.join('/');
}

function extractXmlRef(
  html: string,
  relativePath: string,
  kind: 'input' | 'output' | 'error',
): XmlLinkRef | null {
  const labelRegex =
    kind === 'input'
      ? /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Input\s+XML\s*(?:<\/a>)?/i
      : kind === 'output'
        ? /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Output\s+XML\s*(?:<\/a>)?/i
        : /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Error\s+XML\s*(?:<\/a>)?/i;

  const match = html.match(labelRegex);
  if (!match) return null;

  const resolvedSchemaHtml = resolveRelativeDocPath(relativePath, match[1]);

  const dtdRegex =
    kind === 'input'
      ? /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Input\s+DTD\s*(?:<\/a>)?/i
      : kind === 'output'
        ? /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Output\s+DTD\s*(?:<\/a>)?/i
        : /<a\s+[^>]*href="([^"]+)"[^>]*>\s*Error\s+DTD\s*(?:<\/a>)?/i;
  const dtdMatch = html.match(dtdRegex);
  const resolvedDtd = dtdMatch ? resolveRelativeDocPath(relativePath, dtdMatch[1]) : null;

  return {
    label: kind === 'input' ? 'Input XML' : kind === 'output' ? 'Output XML' : 'Error XML',
    schemaHtmlPath: resolvedSchemaHtml,
    xmlPath: null,
    xsdPath: null,
    dtdPath: resolvedDtd,
  };
}

export function parseSchemaHtmlLinks(
  schemaHtml: string,
  schemaHtmlPath: string,
): { xmlPath: string | null; xsdPath: string | null; dtdPath: string | null; schemaSummary: string | null } {
  const xmlMatch = schemaHtml.match(/<a\s+[^>]*href="([^"]+\.xml)"[^>]*>\s*XML\s*<\/a>/i);
  const xsdMatch = schemaHtml.match(/<a\s+[^>]*href="([^"]+\.xsd)"[^>]*>\s*XML\s*Schema\s*<\/a>/i);
  const dtdMatch = schemaHtml.match(/<a\s+[^>]*href="([^"]+dtd\.txt)"[^>]*>\s*DTD\s*<\/a>/i);

  const xmlPath = xmlMatch ? resolveRelativeDocPath(schemaHtmlPath, xmlMatch[1]) : null;
  const xsdPath = xsdMatch ? resolveRelativeDocPath(schemaHtmlPath, xsdMatch[1]) : null;
  const dtdPath = dtdMatch ? resolveRelativeDocPath(schemaHtmlPath, dtdMatch[1]) : null;

  let schemaSummary: string | null = null;
  const descMatch = schemaHtml.match(
    /<td[^>]*class="protectedtext"[^>]*>([\s\S]{20,600}?)<\/td>/i,
  );
  if (descMatch) {
    const cleaned = stripTags(descMatch[1]);
    if (cleaned && !cleaned.startsWith('View XML')) {
      schemaSummary = cleaned;
    }
  }

  return { xmlPath, xsdPath, dtdPath, schemaSummary };
}

export function parseJavadocHtml(html: string, relativePath: string): XapiDocEntry | null {
  const normalized = relativePath.replace(/\\/g, '/');
  const marker = 'api_javadocs/';
  const idx = normalized.indexOf(marker);
  const relFromJavadocs = idx >= 0 ? normalized.slice(idx + marker.length) : normalized;

  if (
    !relFromJavadocs.startsWith('com/yantra/api/') ||
    !relFromJavadocs.endsWith('.html') ||
    relFromJavadocs.endsWith('package-summary.html') ||
    relFromJavadocs.endsWith('package-tree.html') ||
    relFromJavadocs.endsWith('package-use.html') ||
    relFromJavadocs.includes('/class-use/')
  ) {
    return null;
  }

  const withoutExt = relFromJavadocs.slice(0, -'.html'.length);
  const parts = withoutExt.split('/');
  const name = parts[parts.length - 1];
  const packageName = parts.slice(0, -1).join('.');
  const id = `${packageName}.${name}`;

  const deprecated =
    /<div class="deprecation-block">/i.test(html) ||
    /<span class="deprecated-label">Deprecated\.<\/span>/i.test(html);

  let deprecationNote: string | null = null;
  let replacementName: string | null = null;
  let replacementId: string | null = null;

  const commentMatch = html.match(/<div class="deprecation-comment">([\s\S]*?)<\/div>/i);
  if (commentMatch) {
    deprecationNote = stripTags(commentMatch[1]);
    const linkMatch = commentMatch[1].match(/<a\s+[^>]*href="([^"]+\.html)"[^>]*>([\s\S]*?)<\/a>/i);
    if (linkMatch) {
      replacementName = stripTags(linkMatch[2]);
      const resolvedReplacement = resolveRelativeDocPath(normalized, linkMatch[1]);
      if (resolvedReplacement) {
        const rIdx = resolvedReplacement.indexOf(marker);
        const rRel = rIdx >= 0 ? resolvedReplacement.slice(rIdx + marker.length) : resolvedReplacement;
        replacementId = rRel.replace(/\.html$/, '').replace(/\//g, '.');
      }
    }
  }

  let description = '';
  const classDescSection = html.match(
    /<section class="class-description"[\s\S]*?<div class="block">([\s\S]*?)<\/div>\s*(?:<dl|<\/section>)/i,
  );
  if (classDescSection) {
    description = stripTags(classDescSection[1]);
  } else {
    const fallbackBlock = html.match(/<div class="block">([\s\S]*?)<\/div>/i);
    if (fallbackBlock) {
      description = stripTags(fallbackBlock[1]);
    }
  }

  const summary =
    description.length > 220
      ? `${description.slice(0, 217).replace(/\s+\S*$/, '')}...`
      : description;

  return {
    id,
    name,
    packageName,
    relativePath: normalized,
    summary,
    description,
    deprecated,
    deprecationNote,
    replacementName,
    replacementId,
    links: {
      input: extractXmlRef(html, normalized, 'input'),
      output: extractXmlRef(html, normalized, 'output'),
      error: extractXmlRef(html, normalized, 'error'),
    },
  };
}
