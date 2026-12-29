// The two plain text files assistants read: llms.txt, the map of the site, and llms-full.txt,
// the whole documentation and the comparisons in one file. Built from the same sources as the pages.
import { site } from '../config';
import { landing } from '../i18n/landing';
import { columns, products, syna, versusPath, words } from './compare';
import { loadDocs } from './docs';

const text = (html: string) => html.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&');
const intro = () => `# Syna\n\n> ${text(landing.en.meta.description)}\n`;

export function llms(): string {
  const { nav, pages } = loadDocs();
  const out = [
    intro(),
    'Syna is free and open source under the AGPL-3.0, with every feature included. It runs with Docker Compose on Linux or macOS. Assistants connect to its MCP server at `/mcp`.',
    '',
    `The whole documentation and the comparisons in one file: ${site}/llms-full.txt`,
    '',
    '## Overview',
    '',
    `- [Home](${site}/): what Syna does`,
    `- [Comparison](${site}/compare/): Syna next to Notion, Slack, Huly, AFFiNE, AppFlowy, Anytype, Outline, Docmost and Mattermost, with a source for every cell`,
    ...products.map((p) => `- [Syna vs ${p.name}](${site}${versusPath(p.name)}): ${p.fair_summary}`),
    `- [For individuals](${site}/for/individuals/): a second brain you host yourself`,
    `- [For small teams](${site}/for/teams/): docs, tasks and chat in one place`,
    `- [For companies](${site}/for/companies/): roles, confidentiality levels and your own model`,
    '',
  ];
  for (const section of nav) {
    out.push(`## ${section.title}`, '');
    for (const slug of section.pages) {
      const page = pages.get(slug)!;
      out.push(`- [${page.title}](${site}${page.url})${page.description ? `: ${page.description}` : ''}`);
    }
    out.push('');
  }
  out.push('## Questions', '');
  for (const [question, answer] of landing.en.faq.items) out.push(`### ${text(question)}`, '', text(answer), '');
  return out.join('\n');
}

/** The comparison as text: one table per tool, with what each cell was checked against. */
function comparisons(): string[] {
  const { asOf, label } = words('en');
  const cell = (c?: { value: string; note: string }) => [c?.value ?? 'unknown', c?.note].filter(Boolean).join('. ').replace(/\|/g, '\\|');
  return products.map((p) => [
    `# Syna vs ${p.name}`, '', `Source: ${site}${versusPath(p.name)} (checked in ${asOf})`, '', p.fair_summary, '',
    `| Feature | Syna | ${p.name} |`, '|---|---|---|',
    ...columns.map(({ key }) => `| ${label(key)} | ${cell(syna.cells[key])} | ${cell(p.cells[key])} |`), '',
  ].join('\n'));
}

export function llmsFull(): string {
  const { order, pages } = loadDocs();
  const parts = order.map((slug) => {
    const page = pages.get(slug)!;
    return `# ${page.title}\n\nSource: ${site}${page.url}\n\n${page.description}\n\n${page.markdown.trim()}\n`;
  });
  return `${intro()}\n${[...parts, ...comparisons()].join('\n---\n\n')}`;
}
