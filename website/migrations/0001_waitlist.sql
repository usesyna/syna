-- Managed cloud waitlist (website/functions/api/waitlist.ts).
CREATE TABLE IF NOT EXISTS waitlist (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT,
  team_size TEXT,
  locale TEXT NOT NULL,
  created_at TEXT NOT NULL,
  consent_at TEXT NOT NULL
);

-- Per-IP rate limit: a salted SHA-256 of the IP address, never the address itself.
-- Rows older than 24 hours are deleted by the function on every request.
CREATE TABLE IF NOT EXISTS waitlist_rate (
  ip_hash TEXT PRIMARY KEY,
  window_start INTEGER NOT NULL,
  hits INTEGER NOT NULL
);
