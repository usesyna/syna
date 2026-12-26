/** The names of servers in a text, one per line; a whole address counts for its name. */
export function hostsIn(text: string): string[] {
  const names = text
    .split(/[\s,]+/)
    .map((entry) => entry.trim().toLowerCase())
    .filter(Boolean)
    .map((entry) => (entry.includes('://') ? (URL.parse(entry)?.hostname ?? entry) : entry))
  return [...new Set(names)]
}

const HOST = /^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$/

/** The first entry that is not the name of a server, if any. */
export function wrongHost(hosts: string[]): string | undefined {
  return hosts.find((host) => !HOST.test(host))
}
