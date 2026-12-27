import { safeNext } from '@/lib/paths'
import { CONTRACTS } from '@/lib/server'

/** Why the app cannot work with a server. */
export type Refusal = 'old' | 'new' | 'off'

/** What `app_contract` of a server means for this app; null when they understand each other. */
export function refusalOf(contract: number | null | undefined | 'missing'): Refusal | null {
  if (contract === null) return 'off'
  if (contract === undefined || contract === 'missing' || contract < CONTRACTS.oldest) return 'old'
  return contract > CONTRACTS.newest ? 'new' : null
}

/** The address of a server as people type it, or null when it cannot be one. */
export function serverAddress(typed: string): string | null {
  const text = typed.trim()
  if (!text || /\s/.test(text)) return null
  try {
    const url = new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`)
    return url.username || url.password || !/\.|^localhost$/.test(url.hostname) ? null : url.origin
  } catch {
    return null
  }
}

/** What people call a server: its address without what is always the same. */
export const serverName = (url: string) => new URL(url).host

export const PLATFORMS = ['ios', 'ipados', 'macos', 'android'] as const
export type Platform = (typeof PLATFORMS)[number]

export interface AppRequest {
  challenge: string
  state: string
  name: string
  platform: Platform
}

/** What the app asks with, from the address it opened; null when something is not right. */
export function appRequest(params: URLSearchParams): AppRequest | null {
  const challenge = params.get('challenge') ?? ''
  const state = params.get('state') ?? ''
  const platform = PLATFORMS.find((item) => item === params.get('platform'))
  const name = params.get('name')?.trim().slice(0, 80)
  if (!/^[\w-]{43}$/.test(challenge) || !/^[\w-]{20,128}$/.test(state) || !platform || !name)
    return null
  return { challenge, state, platform, name }
}

/** Where the browser hands the answer to the app. */
export function appCallback(state: string, code?: string): string {
  const query = new URLSearchParams(code ? { code, state } : { state })
  return `syna://signed-in?${query}`
}

/** Where the app opens the browser to be let in. */
export const AUTHORIZE = '/app/authorize'

/** The page of an address that the app can open, or null where the browser has to stay. */
export function pageToOpen(location: {
  pathname: string
  search: string
  hash?: string
}): string | null {
  if (location.pathname === '/login') {
    const next = safeNext(new URLSearchParams(location.search).get('next'))
    return next && pageToOpen(new URL(next, 'https://a.invalid'))
  }
  if (!/^\/(w|messages|capture|settings)(\/|$)/.test(location.pathname)) return null
  return `${location.pathname}${location.search}${location.hash ?? ''}`
}

/** The link that opens a page of a server in the app. */
export const appLink = (url: string) => `syna://open?url=${encodeURIComponent(url)}`

/** The app a sign-in returns to, for the server to end this session once the app is in. */
export function signsInForApp(next: string | null): { for_app?: string } {
  const [path, query] = next?.split('?') ?? []
  if (path !== AUTHORIZE) return {}
  const request = appRequest(new URLSearchParams(query))
  return request ? { for_app: request.challenge } : {}
}
