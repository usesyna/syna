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

const SIGNING_IN = 'syna.app.signing-in'

/** Remembers that whoever signs in now does it to let this app in, and had not before. */
export function signsInForApp(request: AppRequest): void {
  sessionStorage.setItem(SIGNING_IN, request.state)
}

/** Whether this browser was signed in to only for this: the server then signs it out. */
export function signedInForApp(request: AppRequest): boolean {
  return sessionStorage.getItem(SIGNING_IN) === request.state
}
