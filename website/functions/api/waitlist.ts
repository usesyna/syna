// POST /api/waitlist: adds an address to the managed cloud waitlist, stored in Cloudflare D1.
// JSON in (or a form post), JSON out. No mail is sent. Schema: migrations/0001_waitlist.sql.
//
// Bindings: WAITLIST_DB (D1). Secret: RATE_LIMIT_SALT (any long random string), used to hash
// IP addresses for the rate limit; the address itself is never stored.

interface D1Result { meta: { changes?: number } }
interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  run(): Promise<D1Result>;
  first<T = Record<string, unknown>>(): Promise<T | null>;
}
interface D1Database { prepare(query: string): D1PreparedStatement }
interface Env { WAITLIST_DB: D1Database; RATE_LIMIT_SALT?: string }
interface Context { request: Request; env: Env }

const MAX_BODY = 4096;
const WINDOW = 3600; // seconds
const MAX_HITS = 8; // attempts per IP hash per window
const KEEP = 86400; // rate-limit rows are deleted after a day
const TEAM_SIZES = new Set(['just-me', '2-10', '11-50', '51-250', '250+']);
const EMAIL = /^[^\s@<>()[\],;:"]+@[^\s@<>()[\],;:"]+\.[^\s@<>()[\],;:".]{2,}$/;

function json(status: number, body: Record<string, unknown>, extra: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...extra },
  });
}

async function sha256(text: string) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

const clean = (value: unknown, max: number) =>
  typeof value === 'string' ? value.replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, max) : '';

// Keeps at most MAX_BODY bytes, whatever Content-Length says, and stops reading at the first chunk
// that goes past it. Null when the body is longer.
async function readText(request: Request): Promise<string | null> {
  if (!request.body) return '';
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    all.set(chunk, at);
    at += chunk.byteLength;
  }
  return new TextDecoder().decode(all);
}

async function readBody(request: Request): Promise<Record<string, unknown> | null> {
  const type = request.headers.get('content-type') || '';
  const raw = await readText(request);
  if (raw === null) return null;
  if (type.includes('application/json')) {
    try {
      const data = JSON.parse(raw);
      return data && typeof data === 'object' && !Array.isArray(data) ? data : null;
    } catch {
      return null;
    }
  }
  if (type.includes('application/x-www-form-urlencoded')) return Object.fromEntries(new URLSearchParams(raw));
  return null;
}

export async function onRequest({ request, env }: Context): Promise<Response> {
  if (request.method !== 'POST') return json(405, { ok: false, error: 'method_not_allowed' }, { allow: 'POST' });

  const origin = request.headers.get('origin');
  if (origin && origin !== new URL(request.url).origin) return json(403, { ok: false, error: 'forbidden' });
  if (Number(request.headers.get('content-length') || 0) > MAX_BODY) return json(413, { ok: false, error: 'too_large' });
  if (!env.WAITLIST_DB || !env.RATE_LIMIT_SALT) return json(500, { ok: false, error: 'not_configured' });

  // Rate limit by a salted hash of the IP, with a salt that also changes every day.
  const now = Math.floor(Date.now() / 1000);
  const ip = request.headers.get('cf-connecting-ip') || 'unknown';
  const day = new Date().toISOString().slice(0, 10);
  const ipHash = await sha256(`${env.RATE_LIMIT_SALT}:${day}:${ip}`);
  const db = env.WAITLIST_DB;
  await db.prepare('DELETE FROM waitlist_rate WHERE window_start < ?1').bind(now - KEEP).run();
  const rate = await db
    .prepare(
      `INSERT INTO waitlist_rate (ip_hash, window_start, hits) VALUES (?1, ?2, 1)
       ON CONFLICT(ip_hash) DO UPDATE SET
         hits = CASE WHEN window_start <= ?2 - ?3 THEN 1 ELSE hits + 1 END,
         window_start = CASE WHEN window_start <= ?2 - ?3 THEN ?2 ELSE window_start END
       RETURNING hits`,
    )
    .bind(ipHash, now, WINDOW)
    .first<{ hits: number }>();
  if (rate && rate.hits > MAX_HITS) return json(429, { ok: false, error: 'rate_limited' }, { 'retry-after': String(WINDOW) });

  const body = await readBody(request);
  if (!body) return json(400, { ok: false, error: 'invalid_request' });

  // The honeypot field is hidden from people: whatever fills it is a bot. Answer as if it worked.
  if (clean(body.website, 200)) return json(200, { ok: true });

  // An address longer than the limit is refused, never shortened into a different one.
  const email = clean(body.email, 1000);
  if (email.length > 254 || !EMAIL.test(email)) return json(400, { ok: false, error: 'invalid_email' });
  const consent = body.consent === true || body.consent === 'true' || body.consent === 'on' || body.consent === '1';
  if (!consent) return json(400, { ok: false, error: 'consent_required' });
  const name = clean(body.name, 100) || null;
  const size = clean(body.team_size, 20);
  const teamSize = TEAM_SIZES.has(size) ? size : null;
  const locale = body.locale === 'it' ? 'it' : 'en';
  const stamp = new Date().toISOString();

  // The same address twice is not an error, and the answer does not tell whether it was already there.
  await db
    .prepare(
      `INSERT INTO waitlist (email, name, team_size, locale, created_at, consent_at)
       VALUES (?1, ?2, ?3, ?4, ?5, ?5)
       ON CONFLICT(email) DO NOTHING`,
    )
    .bind(email, name, teamSize, locale, stamp)
    .run();
  return json(200, { ok: true });
}
