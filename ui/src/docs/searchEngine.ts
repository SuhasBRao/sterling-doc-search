import type { XapiDocEntry } from './xapidocsParser';

export type XmlTabKind = 'input' | 'output' | 'error';

export interface SearchMatch {
  entry: XapiDocEntry;
  score: number;
  matchReason: string;
}

export interface SearchResponse {
  query: string;
  normalizedTokens: string[];
  preferredTab: XmlTabKind | null;
  totalIndexed: number;
  latencyMs: number;
  results: SearchMatch[];
}

const STOP_WORDS = new Set([
  'what',
  'is',
  'the',
  'api',
  'apis',
  'for',
  'to',
  'a',
  'an',
  'how',
  'do',
  'i',
  'can',
  'we',
  'use',
  'of',
  'in',
  'on',
  'with',
  'xml',
  'show',
  'me',
  'find',
  'get',
  'fetch',
]);

const SYNONYMS: Record<string, string[]> = {
  modifying: ['manage', 'modify', 'update', 'change'],
  modify: ['manage', 'modify', 'update', 'change'],
  update: ['adjust', 'manage', 'modify', 'update', 'change'],
  updating: ['adjust', 'manage', 'modify', 'update', 'change'],
  edit: ['manage', 'modify', 'change'],
  create: ['create', 'manage'],
  remove: ['delete', 'manage'],
  delete: ['delete', 'manage'],
  lookup: ['get', 'list'],
  inspect: ['get', 'details'],
  details: ['details', 'list'],
  stock: ['inventory', 'supply'],
  qty: ['quantity', 'inventory'],
};

const KNOWN_TYPO_DOMAIN_WORDS = [
  'inventory',
  'adjust',
  'manage',
  'modify',
  'order',
  'shipment',
  'item',
  'release',
  'schedule',
  'reserve',
  'supply',
  'demand',
  'promotion',
  'price',
  'catalog',
  'organization',
  'enterprise',
  'customer',
  'invoice',
  'payment',
  'return',
  'transfer',
  'receipt',
  'receive',
  'task',
  'wave',
  'node',
  'capacity',
];

export function levenshtein(a: string, b: string): number {
  if (a === b) return 0;
  if (a.length === 0) return b.length;
  if (b.length === 0) return a.length;

  const prev = new Array<number>(b.length + 1);
  const curr = new Array<number>(b.length + 1);
  for (let j = 0; j <= b.length; j++) prev[j] = j;

  for (let i = 1; i <= a.length; i++) {
    curr[0] = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      curr[j] = Math.min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost);
    }
    for (let j = 0; j <= b.length; j++) prev[j] = curr[j];
  }
  return prev[b.length];
}

function splitCamelTokens(name: string): string[] {
  return name
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
}

function correctTypo(token: string): string {
  if (token.length < 4) return token;
  if (KNOWN_TYPO_DOMAIN_WORDS.includes(token)) return token;
  let best = token;
  let bestDist = 3;
  for (const word of KNOWN_TYPO_DOMAIN_WORDS) {
    if (Math.abs(word.length - token.length) > 2) continue;
    const d = levenshtein(token, word);
    if (d < bestDist) {
      bestDist = d;
      best = word;
    }
  }
  return best;
}

export function parseQueryIntent(rawQuery: string): {
  tokens: string[];
  preferredTab: XmlTabKind | null;
} {
  const lower = rawQuery.toLowerCase().trim();
  let preferredTab: XmlTabKind | null = null;
  if (/\binput\s+xml\b/i.test(lower)) preferredTab = 'input';
  else if (/\boutput\s+xml\b/i.test(lower)) preferredTab = 'output';
  else if (/\berror\s+xml\b/i.test(lower)) preferredTab = 'error';

  const rawTokens = lower.split(/[^a-z0-9_]+/).filter(Boolean);
  const cleaned = rawTokens
    .filter((t) => !STOP_WORDS.has(t) && t !== 'input' && t !== 'output' && t !== 'error')
    .map(correctTypo);

  const tokens = cleaned.length > 0 ? cleaned : rawTokens.map(correctTypo);
  return { tokens, preferredTab };
}

export function searchXapiDocs(
  entries: XapiDocEntry[],
  rawQuery: string,
  limit = 30,
): SearchResponse {
  const start = Date.now();
  const trimmed = rawQuery.trim();
  const { tokens, preferredTab } = parseQueryIntent(trimmed);

  if (!trimmed) {
    const featured = entries
      .filter((e) => !e.deprecated)
      .slice(0, limit)
      .map((entry) => ({
        entry,
        score: 1,
        matchReason: entry.packageName,
      }));
    return {
      query: rawQuery,
      normalizedTokens: [],
      preferredTab: null,
      totalIndexed: entries.length,
      latencyMs: Math.max(1, Date.now() - start),
      results: featured,
    };
  }

  const qLower = trimmed.toLowerCase();
  const scored: SearchMatch[] = [];

  for (const entry of entries) {
    const nameLower = entry.name.toLowerCase();
    const camelTokens = splitCamelTokens(entry.name);
    const pkgLower = entry.packageName.toLowerCase();
    const descLower = entry.description.toLowerCase();

    let score = 0;
    const reasons: string[] = [];

    if (nameLower === qLower) {
      score += 120;
      reasons.push('Exact API name');
    } else if (nameLower.startsWith(qLower)) {
      score += 85;
      reasons.push('Name prefix');
    } else if (tokens.length === 1 && nameLower === tokens[0]) {
      score += 110;
      reasons.push('Exact API match');
    } else if (tokens.length === 1 && nameLower.includes(tokens[0])) {
      score += 70;
      reasons.push('Name match');
    }

    let matchedTokenCount = 0;
    for (const token of tokens) {
      let tokenScore = 0;
      const expanded = SYNONYMS[token] ?? [token];

      if (camelTokens.includes(token)) {
        tokenScore = Math.max(tokenScore, 34);
      } else if (camelTokens.some((ct) => ct.startsWith(token))) {
        tokenScore = Math.max(tokenScore, 26);
      } else if (camelTokens.some((ct) => levenshtein(ct, token) <= (token.length >= 6 ? 2 : 1))) {
        tokenScore = Math.max(tokenScore, 22);
      } else if (expanded.some((syn) => camelTokens.includes(syn))) {
        tokenScore = Math.max(tokenScore, 24);
      }

      if (pkgLower.includes(token)) {
        tokenScore = Math.max(tokenScore, 14);
      }
      if (descLower.includes(token)) {
        tokenScore += 10;
      } else if (expanded.some((syn) => descLower.includes(syn))) {
        tokenScore += 7;
      }

      if (tokenScore > 0) {
        matchedTokenCount += 1;
        score += tokenScore;
      }
    }

    if (tokens.length > 1 && matchedTokenCount === tokens.length) {
      score += 28;
      reasons.push('All terms matched');
    }

    // Prefer concise API names whose camelCase tokens are mostly covered by the query
    const unmatchedCamel = Math.max(0, camelTokens.length - matchedTokenCount);
    score -= unmatchedCamel * 4;

    if (preferredTab && entry.links[preferredTab]) {
      score += 8;
    }

    if (score <= 0) continue;

    if (entry.deprecated) {
      score -= 8;
      if (entry.replacementName) {
        reasons.push(`Deprecated, replaced by ${entry.replacementName}`);
      } else {
        reasons.push('Deprecated');
      }
    } else if (reasons.length === 0) {
      reasons.push(entry.packageName);
    }

    scored.push({
      entry,
      score: Math.round(score),
      matchReason: reasons[0],
    });
  }

  scored.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    if (a.entry.deprecated !== b.entry.deprecated) return a.entry.deprecated ? 1 : -1;
    return a.entry.name.localeCompare(b.entry.name);
  });

  return {
    query: rawQuery,
    normalizedTokens: tokens,
    preferredTab,
    totalIndexed: entries.length,
    latencyMs: Math.max(1, Date.now() - start),
    results: scored.slice(0, limit),
  };
}
