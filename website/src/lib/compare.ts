// The comparison data (src/data/compare.json) in the words of a locale, shared by the big table,
// the pages about a single tool and the text files for assistants.
import data from '../data/compare.json';
import { compare } from '../i18n/compare';
import { notesIt } from '../i18n/compare-notes';
import type { Locale } from '../i18n/ui';

export interface Cell { value: string; note: string; source: string }
export interface Product { name: string; tagline_one_line: string; cells: Record<string, Cell>; fair_summary?: string }

export const columns: { key: string; label: string }[] = data.columns;
export const syna = data.syna as Product;
export const products = data.products as Product[];

export const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
export const versusPath = (name: string) => `/compare/${slug(name)}/`;

export function words(locale: Locale) {
  const t = compare[locale];
  const [year, month] = String(data.as_of).split('-').map(Number);
  return {
    asOf: new Date(Date.UTC(year, (month || 1) - 1, 1)).toLocaleDateString(locale === 'it' ? 'it-IT' : 'en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }),
    label: (key: string) => t.columns[key] ?? columns.find((c) => c.key === key)?.label ?? key,
    value: (v = 'unknown') => t.values[v] ?? v,
    note: (p: Product, key: string) => (locale === 'it' ? notesIt[p.name]?.[key] : undefined) ?? p.cells[key]?.note ?? '',
    tagline: (p: Product) => t.taglines[p.name] ?? p.tagline_one_line,
    summary: (p: Product) => t.summaries[p.name] ?? p.fair_summary ?? '',
  };
}

export const tone = (v = 'unknown') => {
  const x = v.toLowerCase();
  if (x === 'unknown') return 'u';
  if (x === 'no' || x === 'proprietary' || x === 'n/a') return 'n';
  if (x === 'partial' || x.startsWith('paid') || x.includes('seat') || x.includes('messages') || x === 'community edition') return 'p';
  if (x.startsWith('yes') || x === 'none') return 'y';
  return '';
};

// What the free edition of each self-hosted tool includes. Same facts and sources as the cells of
// the big table, read with one question: is it there without a paid licence?
export const freeColumns = ['databases', 'chat', 'mcp', 'ai', 'free_limits'];
const freeValues: Record<string, Record<string, string>> = {
  AFFiNE: { mcp: 'yes, reads only' },
  AppFlowy: { mcp: 'paid', ai: 'unknown' },
  Outline: { ai: 'paid' },
  Docmost: { databases: 'paid', mcp: 'paid', ai: 'paid' },
  Mattermost: { mcp: 'paid' },
};
export const freeProducts = [syna, ...products.filter((p) => p.cells.self_host.value !== 'no')];
export const freeValue = (p: Product, key: string) => freeValues[p.name]?.[key] ?? p.cells[key]?.value ?? 'unknown';

/** One footnote per distinct source, numbered in the order the cells show them. */
export function footnotes(shown: Product[]) {
  const sources: string[] = [];
  for (const p of shown) for (const c of columns) {
    const url = p.cells[c.key]?.source;
    if (url && !sources.includes(url)) sources.push(url);
  }
  return { sources, sourceNo: (url = '') => sources.indexOf(url) + 1 };
}
