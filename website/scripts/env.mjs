// Reads the two env examples of the repository and writes the configuration reference,
// so that the documented settings, defaults and descriptions cannot drift from them.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const VARIABLE = /^(#\s*)?([A-Z][A-Z0-9_]*)=(.*)$/;
const SECTION = /^#\s*---\s*(.+?)\s*---\s*$/;

/** Sections of an env file, each with its variables, defaults and comments. */
export function parseEnv(text) {
  const sections = [];
  let section = null;
  let comment = [];
  let shared = null; // the comment of a run of variables that follow one comment block
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd();
    const header = line.match(SECTION);
    if (header) {
      section = { title: header[1], note: '', variables: [] };
      sections.push(section);
      comment = [];
      shared = null;
      continue;
    }
    const variable = line.match(VARIABLE);
    if (variable && section) {
      let text = comment.join('\n');
      // A lone "#" separates the note of a section from the comment of its first variable.
      const split = text.split(/\n#?\s*\n/);
      if (comment.length && comment.includes('')) {
        section.note = [section.note, split.slice(0, -1).join(' ')].filter(Boolean).join(' ');
        text = split.at(-1);
      }
      // A wrapped comment is one paragraph; a line ending with a number ends a sentence.
      if (comment.length) {
        shared = text
          .replace(/(\d)\n(?=[A-Z])/g, '$1. ')
          .replace(/\n/g, ' ')
          .replace(/openssl rand -hex \d+/g, '`$&`')
          .trim();
      }
      section.variables.push({
        name: variable[2],
        value: variable[3],
        commented: Boolean(variable[1]),
        description: shared || '',
      });
      comment = [];
      continue;
    }
    if (line.startsWith('#')) {
      if (!comment.length && !shared) comment = [];
      if (shared !== null && !comment.length) shared = null;
      comment.push(line.replace(/^#\s?/, ''));
      continue;
    }
    if (line === '') {
      comment = [];
      shared = null;
    }
  }
  return sections;
}

export function envFiles(repo) {
  return {
    production: parseEnv(readFileSync(join(repo, '.env.production.example'), 'utf8')),
    development: parseEnv(readFileSync(join(repo, '.env.example'), 'utf8')),
  };
}

/** Every variable name of the two env examples. */
export function envNames(repo) {
  const { production, development } = envFiles(repo);
  return new Set([...production, ...development].flatMap((s) => s.variables.map((v) => v.name)));
}

const code = (value) => (value === '' ? 'empty' : `\`${value}\``);

function entry(variable, other) {
  const lines = [`### ${variable.name}`, ''];
  const shown = (v) => (v.commented ? `not set (example: \`${v.value}\`)` : code(v.value));
  let defaults;
  if (variable.file === 'production' && other && other.value === variable.value && !other.commented) {
    defaults = `Default in both examples: ${code(variable.value)}.`;
  } else if (variable.file === 'production') {
    defaults = `Production example: ${shown(variable)}.` + (other ? ` Development example: ${shown(other)}.` : '');
  } else {
    defaults = `Development example: ${shown(variable)}.`;
  }
  lines.push(`<p class="env-default">${defaults.replace(/`([^`]+)`/g, '<code>$1</code>')}</p>`, '');
  const description = (variable.description || other?.description || '').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  if (description) lines.push(description, '');
  return lines.join('\n');
}

/** The generated part of docs/reference/configuration.md, as Markdown. */
export function configurationReference(repo) {
  const { production, development } = envFiles(repo);
  const devByName = new Map(development.flatMap((s) => s.variables.map((v) => [v.name, v])));
  const seen = new Set();
  const out = ['## Production settings', ''];
  out.push('From `.env.production.example`, in the order of the file.', '');
  for (const section of production) {
    out.push(`<h3 class="env-section">${section.title}</h3>`, '');
    if (section.note) out.push(section.note, '');
    for (const variable of section.variables) {
      seen.add(variable.name);
      out.push(entry({ ...variable, file: 'production' }, devByName.get(variable.name)));
    }
  }
  out.push('## Other settings', '');
  out.push(
    'From `.env.example`: the settings the production example leaves out. They work in `.env.production` too.',
    '',
  );
  for (const section of development) {
    const rest = section.variables.filter((v) => !seen.has(v.name));
    if (!rest.length) continue;
    out.push(`<h3 class="env-section">${section.title}</h3>`, '');
    if (section.note) out.push(section.note, '');
    for (const variable of rest) {
      seen.add(variable.name);
      out.push(entry({ ...variable, file: 'development' }));
    }
  }
  return out.join('\n');
}
