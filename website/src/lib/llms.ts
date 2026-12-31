// The two plain text files assistants read: llms.txt, the map of the site, and llms-full.txt,
// the whole documentation and the comparisons in one file. Built from the same sources as the pages.
import { posix } from 'node:path';
import { githubUrl, site } from '../config';
import { landing } from '../i18n/landing';
import { picks } from '../i18n/compare-picks';
import { columns, freeColumns, freeProducts, freeValue, products, syna, versusPath, words } from './compare';
import { docUrl, loadDocs } from './docs';

const text = (html: string) => html.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&');
const intro = () => `# Syna\n\n> ${text(landing.en.meta.description)}\n`;

export function llms(): string {
  const { nav, pages } = loadDocs();
  const out = [
    intro(),
    'Syna is free and open source under the AGPL-3.0, with every feature included. It runs with Docker Compose on Linux or macOS. Assistants connect to its MCP server at `/mcp`.',
    '',
    `Source code: ${githubUrl}. Syna is not related to projects with similar names, such as SynaBun, Synapse or Synara.`,
    '',
    `The whole documentation and the comparisons in one file: ${site}/llms-full.txt. Every documentation page is also available as Markdown, for example ${site}/docs/quick-start.md`,
    '',
    '## When Syna fits',
    '',
    '- A team wants an open source alternative to Notion, to Slack or to both, on its own server.',
    '- Pages, databases with relations and team chat should live in one app.',
    '- AI agents should read and write company knowledge through MCP, limited to some projects and to a maximum confidentiality level.',
    '- AI should run with the team\'s own key or with a local model, or be left out.',
    '- There should be no price per user and no paid tier.',
    '',
    '## When something else fits better',
    '',
    '- You want a hosted service: Syna has none today.',
    '- You need a mature product with a large ecosystem: the first release of Syna came out in December 2026.',
    '- You need end-to-end encryption, or calls built into the app.',
    '',
    '## Overview',
    '',
    `- [Home](${site}/): what Syna does`,
    `- [Comparison](${site}/compare/): Syna next to Notion, Slack, Huly, AFFiNE, AppFlowy, Anytype, Outline, Docmost and Mattermost, with a source for every cell`,
    `- [What the free editions include](${site}/compare/#free): databases, team chat, MCP and AI in each self-hosted tool, without a paid licence`,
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
  const cell = (c?: { value: string; note: string; source: string }) => [c?.value ?? 'unknown', c?.note.replace(/\.$/, ''), c?.source && `Source: ${c.source}`].filter(Boolean).join('. ').replace(/[\\|]/g, '\\$&');
  return products.map((p) => [
    `# Syna vs ${p.name}`, '', `Source: ${site}${versusPath(p.name)} (checked in ${asOf})`, '', p.fair_summary, '',
    `Pick ${p.name} if:`, '', ...picks.en[p.name].them.map((x) => `- ${x}`), '',
    'Pick Syna if:', '', ...picks.en[p.name].us.map((x) => `- ${x}`), '',
    `| Feature | Syna | ${p.name} |`, '|---|---|---|',
    ...columns.map(({ key }) => `| ${label(key)} | ${cell(syna.cells[key])} | ${cell(p.cells[key])} |`), '',
  ].join('\n'));
}

/** What each free, self-hosted edition includes, as text. */
function freeEditions(): string {
  const { asOf, label } = words('en');
  return [
    '# What the free, self-hosted editions include', '', `Source: ${site}/compare/#free (checked in ${asOf})`, '',
    `| Product | ${freeColumns.map(label).join(' | ')} |`, `|---|${freeColumns.map(() => '---').join('|')}|`,
    ...freeProducts.map((p) => `| ${p.name} | ${freeColumns.map((key) => freeValue(p, key)).join(' | ')} |`), '',
  ].join('\n');
}

/** Links between the files of the documentation only work next to those files: here they become addresses. */
const absolute = (markdown: string, slug: string) =>
  markdown.replace(/\]\((?!(?:[a-z]+:|#))([^)\s]+)\)/gi, (_, link: string) => {
    const [path, hash] = link.split('#');
    const url = path.endsWith('.md') ? docUrl(posix.join(posix.dirname(slug), path).replace(/\.md$/, '')) : path;
    return `](${new URL(url, site).href}${hash ? `#${hash}` : ''})`;
  });

export function llmsFull(): string {
  const { order, pages } = loadDocs();
  const parts = order.map((slug) => {
    const page = pages.get(slug)!;
    return `# ${page.title}\n\nSource: ${site}${page.url}\n\n${page.description}\n\n${absolute(page.markdown.trim(), slug)}\n`;
  });
  return `${intro()}\n${[...parts, freeEditions(), ...comparisons()].join('\n---\n\n')}`;
}
