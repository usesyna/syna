/*
 * The service worker of the installed app. It does two things and nothing
 * else: it shows push notifications, and it opens the right place when one is
 * clicked. It caches nothing, so the app always comes from the network.
 */

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

function readPayload(event) {
  try {
    return event.data ? event.data.json() : {}
  } catch {
    return { body: event.data ? event.data.text() : '' }
  }
}

self.addEventListener('push', (event) => {
  const data = readPayload(event)
  const title = data.title || 'Syna'
  event.waitUntil(
    self.registration.showNotification(title, {
      body: data.body || '',
      // One notification per place: a newer one replaces the older.
      tag: data.tag || undefined,
      renotify: Boolean(data.tag),
      icon: '/icon-192.png',
      badge: '/icon-192.png',
      data: { path: typeof data.path === 'string' ? data.path : '/' },
    }),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const path = event.notification.data && event.notification.data.path
  // Only addresses inside the app open from a notification.
  const target =
    typeof path === 'string' && path.startsWith('/') && !path.startsWith('//') ? path : '/'
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      for (const client of windows) {
        // The half beside is a frame of a window that is in the list too.
        if (client.frameType === 'nested') continue
        if (new URL(client.url).origin === self.location.origin && 'focus' in client) {
          await client.focus()
          if ('navigate' in client) await client.navigate(target)
          return
        }
      }
      await self.clients.openWindow(target)
    })(),
  )
})
