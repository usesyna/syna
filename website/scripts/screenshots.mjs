// Takes the landing page's screenshots from a running Syna with the English sample loaded.
//
//   node website/scripts/screenshots.mjs --base http://localhost:5180 --accounts demo.json
//
// --base      the address of the web app (the one people open), not of the API
// --accounts  the file written by `syna demo seed --json <path>` (passwords of the sample people)
// --password  instead of --accounts: the one password given to `syna demo seed --password`
// --only      comma-separated slot names, to retake some of them
//
// Each slot signs in as the person it names, opens one screen, brings it to the state the
// slot describes and writes website/assets/screens/<slot>.png at 2x in the light theme.
// It only reads, except that opening a conversation marks it read for that person, so it can
// run again on the same instance. Playwright comes from the frontend's dependencies
// (`pnpm --dir frontend install`, then `pnpm --dir frontend exec playwright install chromium`);
// SCREENSHOTS_BROWSER=chrome uses the installed Chrome instead.
import { mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const SITE = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(SITE, 'assets', 'screens');
const { chromium } = createRequire(join(SITE, '..', 'frontend', 'package.json'))('@playwright/test');

const { values: args } = parseArgs({
  options: {
    base: { type: 'string' },
    accounts: { type: 'string' },
    password: { type: 'string' },
    only: { type: 'string' },
  },
});
if (!args.base || (!args.accounts && !args.password)) {
  console.error('Usage: node website/scripts/screenshots.mjs --base <web address> (--accounts <demo.json> | --password <password>) [--only a,b]');
  process.exit(2);
}
const BASE = args.base.replace(/\/$/, '');
const accounts = args.accounts ? JSON.parse(readFileSync(args.accounts, 'utf8')).accounts : null;
const password = (persona) => (accounts ? accounts.find((a) => a.persona === persona)?.password : args.password);

// The people of the sample, by the persona `syna demo seed` gives them.
const MAYA = 'admin';
const DANIEL = 'writer';
const PRIYA = 'reader';

// --- Session and lookups ---------------------------------------------------------

const browser = await chromium.launch({ channel: process.env.SCREENSHOTS_BROWSER || undefined });

async function signIn(persona, viewport) {
  const context = await browser.newContext({
    viewport,
    deviceScaleFactor: 2,
    colorScheme: 'light',
    reducedMotion: 'reduce',
    locale: 'en-GB',
    timezoneId: 'UTC',
  });
  // The app's own theme choice wins over the system's: ask for light, full glass.
  await context.addInitScript(() => {
    localStorage.setItem('syna.theme', 'light');
    localStorage.removeItem('syna.transparency');
  });
  const login = await context.request.post(`${BASE}/api/v1/auth/login`, {
    data: { email: `${persona}@demo.example`, password: password(persona) },
  });
  if (!login.ok()) throw new Error(`Signing in as ${persona}@demo.example failed (${login.status()}).`);
  const api = async (path) => {
    const response = await context.request.get(`${BASE}/api/v1${path}`);
    if (!response.ok()) throw new Error(`GET ${path} answered ${response.status()}.`);
    return response.json();
  };
  const workspace = (await api('/workspaces')).find((w) => w.is_sample && w.kind === 'company');
  if (!workspace) throw new Error(`${persona}@demo.example sees no sample workspace: run syna demo seed.`);
  if (workspace.name !== 'Larchwood') throw new Error(`The sample is "${workspace.name}": the slots need the English one (Larchwood).`);
  // Some of them have a personal workspace too: the sidebar and the lists show the sample only.
  const { user } = await api('/auth/me');
  await context.addInitScript((id) => localStorage.setItem(`syna.sidebar.mode.${id}`, 'solo'), user.id);
  const projects = await api(`/workspaces/${workspace.id}/projects`);
  const project = (name) => {
    const found = projects.find((p) => p.name === name);
    if (!found) throw new Error(`No project "${name}" for ${persona}.`);
    return found;
  };
  /** The address of a page, database or whiteboard of the sample, found by its exact title. */
  const pageUrl = async (title) => {
    // Suggestions match the beginnings of words: ask with the plain words of the title only.
    const words = title.split(/\s+/).filter((word) => /^\p{L}+$/u.test(word)).join(' ');
    const { items } = await api(`/search/suggest?q=${encodeURIComponent(words)}&workspace_id=${workspace.id}`);
    const hit = items.find((item) => item.title === title && (item.page_id || item.whiteboard_id));
    if (!hit) throw new Error(`No page titled "${title}" for ${persona}.`);
    const slug = projects.find((p) => p.id === hit.project_id).slug;
    return hit.whiteboard_id
      ? `/w/${workspace.slug}/p/${slug}/whiteboards/${hit.whiteboard_id}`
      : `/w/${workspace.slug}/p/${slug}/pages/${hit.page_id}`;
  };
  const page = await context.newPage();
  return { context, page, api, workspace, project, pageUrl, ws: `/w/${workspace.slug}`, settings: `/settings/w/${workspace.slug}` };
}

/** Opens an address of the app and waits until it has settled. */
async function open(page, path) {
  await page.goto(BASE + path, { waitUntil: 'networkidle' });
  await settle(page);
}

async function settle(page) {
  await page.evaluate(() => document.fonts.ready);
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(800);
}

/** The app's working sheet: the top bar and the page under it, without the sidebar. */
const sheet = (page) => page.locator('main').locator('xpath=..');

/** No caret, no focus ring and no hover state left over from getting there. */
async function quiet(page) {
  await page.addStyleTag({ content: '*{caret-color:transparent !important}' });
  await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
}

async function shoot(target, slot) {
  const path = join(OUT, `${slot}.png`);
  await target.screenshot({ path, animations: 'disabled' });
  console.log(`wrote ${path}`);
}

/** One part of a page with a margin of the page around it. */
async function shootAround(page, target, slot, margin = 32) {
  const box = await target.boundingBox();
  const path = join(OUT, `${slot}.png`);
  const clip = { x: box.x - margin, y: box.y - margin, width: box.width + 2 * margin, height: box.height + 2 * margin };
  await page.screenshot({ path, clip, animations: 'disabled' });
  console.log(`wrote ${path}`);
}

// --- Slots -----------------------------------------------------------------------

const slots = {
  // The hero: a page as a reader with Internal clearance sees it, a citation's preview open.
  async 'page-citation'() {
    const s = await signIn(PRIYA, { width: 1440, height: 500 });
    await open(s.page, await s.pageUrl('Dispatch 3.0 launch plan'));
    const citation = s.page.getByText('Call with Harbourline ops: rollout order').first();
    await citation.scrollIntoViewIfNeeded();
    // The citation low in the window, so that its preview opens above it; the window is short
    // enough that the wide dates table above is scrolled away. The link to a page this reader
    // cannot open, on the next line, is left out by the server.
    const top = await citation.evaluate((node) => node.getBoundingClientRect().top);
    await s.page.locator('main').evaluate((main, by) => main.scrollBy(0, by), top - 400);
    await settle(s.page);
    await quiet(s.page);
    await citation.hover();
    await s.page.getByRole('dialog').or(s.page.locator('[data-radix-popper-content-wrapper]')).first().waitFor();
    await s.page.waitForTimeout(400);
    await shoot(s.page, 'page-citation');
    await s.context.close();
  },

  // A saved conversation of Ask Syna: two answered questions with their numbered sources.
  async 'ask-answer'() {
    const s = await signIn(MAYA, { width: 1020, height: 820 });
    const { items } = await s.api(`/ask/conversations?workspace_id=${s.workspace.id}`);
    const saved = items.find((c) => c.title === 'When is Dispatch 3.0 generally available?');
    if (!saved) throw new Error('The saved conversation of the sample is missing.');
    await open(s.page, `${s.ws}/ask/${saved.id}`);
    // The sample has no model provider: hide the notice that says so, as a person may.
    const hide = s.page.getByRole('button', { name: 'Hide this notice' });
    if (await hide.isVisible()) await hide.click();
    // The conversation opens on its latest turn: show it from the first question.
    await s.page.locator('main').evaluate((main) => main.scrollTo(0, 0));
    await settle(s.page);
    await quiet(s.page);
    await shoot(sheet(s.page), 'ask-answer');
    await s.context.close();
  },

  // The same search by Daniel (Restricted) and then Priya (Internal), one above the other.
  async 'search-access'() {
    const halves = [];
    for (const persona of [DANIEL, PRIYA]) {
      const s = await signIn(persona, { width: 1020, height: 548 });
      await open(s.page, `${s.ws}/search?q=${encodeURIComponent('harbourline renewal')}`);
      await quiet(s.page);
      halves.push(await sheet(s.page).screenshot({ animations: 'disabled' }));
      await s.context.close();
    }
    await stack(halves, 'search-access');
  },

  // Settings, People and access: the confidentiality levels open, as the owner.
  async levels() {
    const s = await signIn(MAYA, { width: 1020, height: 700 });
    await open(s.page, `${s.settings}/people?open=ws.levels`);
    await quiet(s.page);
    await shoot(sheet(s.page), 'levels');
    await s.context.close();
  },

  // The invite of one person to some projects only, with what they will see. Nothing is sent.
  async invite() {
    const s = await signIn(MAYA, { width: 1020, height: 1040 });
    await open(s.page, `${s.settings}/people?invite=1`);
    const dialog = s.page.getByRole('dialog');
    await dialog.getByRole('textbox').first().fill('marta.villa@demo.example');
    await dialog.getByRole('radio', { name: /Only the ones I choose/ }).click();
    await dialog.getByRole('checkbox', { name: /Engineering/ }).click();
    const notice = dialog.getByRole('button', { name: /dismiss|hide/i });
    if (await notice.isVisible()) await notice.click();
    await s.page.evaluate(() => document.activeElement?.blur());
    await quiet(s.page);
    await shoot(dialog, 'invite');
    await s.context.close();
  },

  // Settings, AI and usage: what the AI may read, open on its choices. A choice saves at
  // once, so nothing is chosen here.
  async ceiling() {
    const s = await signIn(MAYA, { width: 1020, height: 820 });
    await open(s.page, `${s.settings}/models?open=ws.aiLimit`);
    await quiet(s.page);
    await shootAround(s.page, s.page.locator('[data-line="ws.aiLimit"]'), 'ceiling');
    await s.context.close();
  },

  // Sources: the connections of the workspace with their health.
  async 'connection-health'() {
    const s = await signIn(MAYA, { width: 1020, height: 620 });
    await open(s.page, `${s.ws}/sources`);
    await quiet(s.page);
    await shoot(sheet(s.page), 'connection-health');
    await s.context.close();
  },

  // The Sources tab of one project: its own connection, "Connect a source" above it.
  async 'project-sources'() {
    const s = await signIn(MAYA, { width: 1020, height: 560 });
    await open(s.page, `${s.ws}/p/${s.project('Engineering').slug}/sources`);
    await quiet(s.page);
    await shoot(sheet(s.page), 'project-sources');
    await s.context.close();
  },

  // Settings, Security, the Passkeys line with one passkey. When the person has none yet,
  // one is added with a virtual authenticator of the browser and named after the device.
  async passkeys() {
    const s = await signIn(MAYA, { width: 1020, height: 900 });
    const cdp = await s.context.newCDPSession(s.page);
    await cdp.send('WebAuthn.enable');
    await cdp.send('WebAuthn.addVirtualAuthenticator', {
      options: { protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true, isUserVerified: true },
    });
    await open(s.page, '/settings/you/security?open=you.passkeys');
    const section = s.page.locator('[data-line="you.passkeys"]');
    if (!(await section.getByText('Work laptop').first().isVisible())) {
      await section.getByRole('button', { name: 'Add this computer' }).click();
      const dialog = s.page.getByRole('dialog');
      await dialog.getByLabel('Your password').fill(password(MAYA));
      await dialog.getByRole('button', { name: 'Continue' }).click();
      const name = dialog.getByLabel('Name');
      await name.waitFor();
      await name.fill('Work laptop');
      await dialog.getByRole('button', { name: 'Done' }).click();
      await dialog.waitFor({ state: 'hidden' });
      await open(s.page, '/settings/you/security?open=you.passkeys');
    }
    await section.scrollIntoViewIfNeeded();
    await quiet(s.page);
    await shootAround(s.page, section, 'passkeys');
    await s.context.close();
  },

  // The #launch channel as Daniel: the working sheet, without the sidebar.
  async conversation() {
    // Wide enough for the channel's name and topic in the top bar.
    const s = await signIn(DANIEL, { width: 1180, height: 760 });
    const channels = await s.api(`/workspaces/${s.workspace.id}/conversations`);
    const launch = channels.find((c) => c.kind === 'channel' && c.name === 'launch');
    if (!launch) throw new Error('The #launch channel of the sample is missing.');
    await open(s.page, `${s.ws}/c/${launch.id}`);
    await quiet(s.page);
    await shoot(sheet(s.page), 'conversation');
    await s.context.close();
  },

  // A whiteboard of the engineering project: the working sheet, without the sidebar.
  async whiteboard() {
    const s = await signIn(DANIEL, { width: 1180, height: 720 });
    await open(s.page, await s.pageUrl('How offline changes reach the planner'));
    await s.page.locator('canvas').first().waitFor();
    await s.page.waitForTimeout(1500);
    await quiet(s.page);
    await shoot(sheet(s.page), 'whiteboard');
    await s.context.close();
  },

};

/** Screenshots one above the other, 8 CSS pixels apart, on a transparent ground. */
async function stack(images, slot) {
  const context = await browser.newContext({ deviceScaleFactor: 1 });
  const page = await context.newPage();
  const sources = images.map((png) => `data:image/png;base64,${png.toString('base64')}`);
  await page.setContent(
    `<style>body{margin:0;background:transparent}div{display:flex;flex-direction:column;gap:16px;width:max-content}img{display:block}</style>` +
      `<div>${sources.map((src) => `<img src="${src}">`).join('')}</div>`,
  );
  await page.evaluate(() => Promise.all([...document.images].map((img) => img.decode())));
  const path = join(OUT, `${slot}.png`);
  await page.locator('div').screenshot({ path, omitBackground: true });
  console.log(`wrote ${path}`);
  await context.close();
}

// --- Run -------------------------------------------------------------------------

mkdirSync(OUT, { recursive: true });
const wanted = args.only ? args.only.split(',').map((name) => name.trim()) : Object.keys(slots);
const unknown = wanted.filter((name) => !(name in slots));
if (unknown.length) {
  console.error(`Unknown slot(s): ${unknown.join(', ')}. Slots: ${Object.keys(slots).join(', ')}.`);
  process.exit(2);
}
let failed = 0;
for (const name of wanted) {
  try {
    await slots[name]();
  } catch (error) {
    failed += 1;
    console.error(`${name}: ${error.message}`);
  }
}
await browser.close();
process.exit(failed ? 1 : 0);
