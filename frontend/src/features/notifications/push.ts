import { registerDevice } from './api'
import type { Device } from './api'

/*
 * Browser push, in three layers: what the browser can do, what the server is
 * set up for, and whether THIS device is subscribed on both sides. A stored
 * flag is never trusted: the server drops a device when its session ends, so
 * every visit compares the browser's own subscription with the server's list.
 */

export type PushState =
  /** This browser cannot receive push (no service worker or push manager). */
  | 'unsupported'
  /** The server has no push keys: nothing to subscribe to. */
  | 'unavailable'
  /** The person blocked notifications for this site in the browser. */
  | 'blocked'
  /** Subscribed here and known by the server. */
  | 'on'
  /** Not subscribed here, or the server no longer has this device. */
  | 'off'

export interface PushFacts {
  browserCanPush: boolean
  serverCanPush: boolean
  permission: NotificationPermission | 'unsupported'
  /** The browser holds a subscription for this site. */
  browserSubscribed: boolean
  /** The server lists the device this browser registered. */
  serverKnows: boolean
}

export function pushState(facts: PushFacts): PushState {
  if (!facts.browserCanPush) return 'unsupported'
  if (!facts.serverCanPush) return 'unavailable'
  if (facts.permission === 'denied') return 'blocked'
  return facts.browserSubscribed && facts.serverKnows ? 'on' : 'off'
}

export function browserCanPush(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    'serviceWorker' in navigator &&
    typeof window !== 'undefined' &&
    'PushManager' in window &&
    'Notification' in window
  )
}

export function permission(): NotificationPermission | 'unsupported' {
  return typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
}

const DEVICE_KEY = 'syna.push.device'

/** The id the server gave to this browser, kept only to find it in the server's list. */
export function rememberedDevice(userId: string): string | null {
  try {
    const stored = JSON.parse(localStorage.getItem(DEVICE_KEY) ?? '{}') as Record<string, string>
    return stored[userId] ?? null
  } catch {
    return null
  }
}

function remember(userId: string, deviceId: string | null) {
  try {
    const stored = JSON.parse(localStorage.getItem(DEVICE_KEY) ?? '{}') as Record<string, string>
    if (deviceId) stored[userId] = deviceId
    else delete stored[userId]
    localStorage.setItem(DEVICE_KEY, JSON.stringify(stored))
  } catch {
    // storage unavailable: the device is simply not recognised next time
  }
}

export function deviceKnown(devices: Device[] | undefined, userId: string): boolean {
  const id = rememberedDevice(userId)
  return Boolean(id && devices?.some((device) => device.id === id))
}

/** Registers the worker of the app. It handles push and clicks, and caches nothing. */
export async function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!browserCanPush()) return null
  try {
    return await navigator.serviceWorker.register('/sw.js', { scope: '/' })
  } catch {
    return null
  }
}

export async function browserSubscription(): Promise<PushSubscription | null> {
  if (!browserCanPush()) return null
  try {
    const registration = await navigator.serviceWorker.getRegistration('/')
    return (await registration?.pushManager.getSubscription()) ?? null
  } catch {
    return null
  }
}

function keyBytes(base64Url: string): Uint8Array<ArrayBuffer> {
  const padded = base64Url
    .replace(/-/g, '+')
    .replace(/_/g, '/')
    .padEnd(Math.ceil(base64Url.length / 4) * 4, '=')
  const raw = atob(padded)
  const bytes = new Uint8Array(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i)
  return bytes
}

/** A short name for this browser, so the person can tell their devices apart. */
export function deviceLabel(): string {
  const agent = navigator.userAgent
  const browser = /Edg\//.test(agent)
    ? 'Edge'
    : /Firefox\//.test(agent)
      ? 'Firefox'
      : /Chrome\//.test(agent)
        ? 'Chrome'
        : /Safari\//.test(agent)
          ? 'Safari'
          : 'Browser'
  const system = /iPhone|iPad/.test(agent)
    ? 'iOS'
    : /Android/.test(agent)
      ? 'Android'
      : /Mac OS X/.test(agent)
        ? 'macOS'
        : /Windows/.test(agent)
          ? 'Windows'
          : /Linux/.test(agent)
            ? 'Linux'
            : ''
  return system ? `${browser} on ${system}` : browser
}

export type SubscribeFailure = 'blocked' | 'dismissed' | 'unsupported' | 'failed'

export class PushError extends Error {
  readonly reason: SubscribeFailure
  constructor(reason: SubscribeFailure) {
    super(reason)
    this.reason = reason
  }
}

/**
 * Asks the browser for permission (the caller does this only after the person
 * turned push on), subscribes, and registers the device with the server.
 */
export async function turnOnPush(publicKey: string, userId: string): Promise<Device> {
  if (!browserCanPush()) throw new PushError('unsupported')
  const result = await Notification.requestPermission()
  if (result === 'denied') throw new PushError('blocked')
  if (result !== 'granted') throw new PushError('dismissed')
  const registration = (await registerWorker()) && (await navigator.serviceWorker.ready)
  if (!registration) throw new PushError('failed')
  let subscription = await registration.pushManager.getSubscription()
  if (!subscription) {
    try {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: keyBytes(publicKey),
      })
    } catch {
      throw new PushError('failed')
    }
  }
  const json = subscription.toJSON()
  if (!json.endpoint || !json.keys?.p256dh || !json.keys.auth) throw new PushError('failed')
  const device = await registerDevice({
    endpoint: json.endpoint,
    keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
    label: deviceLabel(),
  })
  remember(userId, device.id)
  return device
}

/** Unsubscribes this browser; the caller removes the device from the server. */
export async function turnOffPush(userId: string): Promise<void> {
  const subscription = await browserSubscription()
  await subscription?.unsubscribe().catch(() => false)
  remember(userId, null)
}
