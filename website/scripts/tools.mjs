// Reads the tools of the agent server from the backend's code and writes their reference,
// so that the documented names, areas, access and descriptions cannot drift from it.
//
// Each tool is registered in backend/src/syna/mcp/ with a decorator call:
//   @tool("name", Arguments, target="...", writes=True, conversations=True, description=(...))
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const MCP = ['backend', 'src', 'syna', 'mcp'];

/** The areas, in the order the reference lists them, with the module of each. */
export const AREAS = [
  { key: 'knowledge', title: 'Knowledge', file: 'tools.py' },
  { key: 'databases', title: 'Databases', file: 'databases.py' },
  { key: 'whiteboards', title: 'Whiteboards', file: 'whiteboards.py' },
  { key: 'pages', title: 'Pages', file: 'pages.py' },
  { key: 'html_pages', title: 'HTML pages', file: 'html_pages.py' },
  { key: 'synced_blocks', title: 'Synced blocks', file: 'synced_blocks.py' },
  { key: 'snippets', title: 'Snippets', file: 'snippets.py' },
  { key: 'files', title: 'Files', file: 'files.py' },
  { key: 'comments', title: 'Comments', file: 'comments.py' },
  { key: 'notifications', title: 'Notifications', file: 'notifications.py' },
  { key: 'favourites', title: 'Favourites', file: 'favourites.py' },
  { key: 'automations', title: 'Automations', file: 'automations.py' },
  { key: 'agents', title: 'Agents of a workspace', file: 'agents.py' },
  { key: 'organisation', title: 'Organisation', file: 'organisation.py' },
  { key: 'guides', title: 'Guides', file: 'guides.py' },
  { key: 'feedback', title: 'Feedback', file: 'feedback.py' },
  { key: 'review', title: 'Review', file: 'review.py' },
  { key: 'sources', title: 'Sources', file: 'sources.py' },
  { key: 'conversations', title: 'Conversations', file: 'conversations.py' },
  { key: 'summaries', title: 'Summaries', file: 'summaries.py' },
  { key: 'skills', title: 'Skills', file: 'skills.py' },
];

/** The text of the adjacent Python string literals in `source` (plain or f-strings). */
function pythonStrings(source, constants) {
  const parts = [...source.matchAll(/(?<!\w)f?"((?:[^"\\]|\\.)*)"/g)].map((m) => m[1]);
  return parts
    .join('')
    .replace(/\\(["\\])/g, '$1')
    .replace(/\{([A-Z_][A-Z0-9_]*)\}/g, (whole, name) => {
      if (!(name in constants)) throw new Error(`agent tools: ${name} in a description is not a constant of its module`);
      return constants[name];
    });
}

/** The texts about writing pages that several tools share. */
function sharedTexts(repo) {
  const source = readFileSync(join(repo, 'backend', 'src', 'syna', 'pages', 'markdown.py'), 'utf8');
  return Object.fromEntries(
    [...source.matchAll(/^([A-Z][A-Z0-9_]*_HELP) = \(\n([\s\S]*?)\n\)$/gm)].map((m) => [m[1], pythonStrings(m[2], {})]),
  );
}

/** Every tool of the agent server, by area. */
export function agentTools(repo) {
  const shared = sharedTexts(repo);
  const registry = readFileSync(join(repo, ...MCP, 'tools.py'), 'utf8');
  const [, sessionTools] = registry.match(/ASSISTANT_ONLY = frozenset\(\s*\{([^}]+)\}/);
  const sessionOnly = new Set([...sessionTools.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]));
  // A module that registers tools and has no area would leave them out of the reference.
  const listed = new Set(AREAS.map((area) => area.file));
  for (const file of readdirSync(join(repo, ...MCP))) {
    if (file.endsWith('.py') && !listed.has(file) && /\n@tool\(/.test(readFileSync(join(repo, ...MCP, file), 'utf8'))) {
      throw new Error(`agent tools: ${file} registers tools but has no area`);
    }
  }
  return AREAS.map((area) => {
    const source = readFileSync(join(repo, ...MCP, area.file), 'utf8');
    const numbers = [...source.matchAll(/^([A-Z_][A-Z0-9_]*) = (\d+)$/gm)].map((m) => [m[1], m[2]]);
    const constants = { ...shared, ...Object.fromEntries(numbers) };
    const tools = [];
    for (const [, call] of source.matchAll(/\n@tool\(([\s\S]*?)\)\n(?:async )?def /g)) {
      const name = call.match(/^\s*"([a-z_]+)"/)?.[1];
      // The description runs from `description=` to the next keyword argument, if any.
      const at = call.indexOf('description=');
      const rest = at < 0 ? '' : call.slice(at + 'description='.length);
      const next = rest.search(/\n\s+[a-z_]+=/);
      const description = next < 0 ? rest : rest.slice(0, next);
      if (!name || !description) throw new Error(`agent tools: a tool of ${area.file} could not be read`);
      tools.push({
        name,
        sessionOnly: sessionOnly.has(name),
        writes: /\bwrites=True\b/.test(call),
        conversations: /\bconversations=True\b/.test(call),
        feedback: /\bfeedback=True\b/.test(call),
        description: pythonStrings(description, constants).trim(),
      });
    }
    if (!tools.length) throw new Error(`agent tools: no tool found in ${area.file}`);
    return { ...area, tools };
  });
}

const cell = (text) => text.replace(/\|/g, '\\|').replace(/\n/g, ' ');

/** The Markdown reference: one table per area, read tools first. */
export function agentToolsReference(repo) {
  const areas = agentTools(repo);
  const total = areas.reduce((sum, area) => sum + area.tools.length, 0);
  const lines = [
    `Syna registers ${total} tools in ${areas.length} areas: ${areas.map((a) => `${a.title.toLowerCase()} (${a.tools.length})`).join(', ')}. ` +
      'A client sees only the tools its token may call. The table summarises their descriptions. Use tools/list for the full descriptions and input schemas.',
  ];
  for (const area of areas) {
    const ordered = [...area.tools.filter((t) => !t.writes), ...area.tools.filter((t) => t.writes)];
    lines.push('', `### ${area.title}`, '', '| Tool | Token | What it does |', '| --- | --- | --- |');
    for (const tool of ordered) {
      // A feedback tool is withheld from strict read-only credentials (a read-only Claude Code token).
      const access = tool.writes ? 'read-write' : tool.feedback ? 'any, except read-only Claude Code tokens' : 'any';
      const grants = [access, tool.conversations ? 'conversations option' : ''];
      const token = tool.sessionOnly ? 'Ask Syna (browser session)' : grants.filter(Boolean).join(', ');
      lines.push(`| \`${tool.name}\` | ${token} | ${cell(tool.description)} |`);
    }
  }
  return lines.join('\n');
}

/** The names of every tool, for the site check. */
export function agentToolNames(repo) {
  return new Set(agentTools(repo).flatMap((area) => area.tools.map((tool) => tool.name)));
}
