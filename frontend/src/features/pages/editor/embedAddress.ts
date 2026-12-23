/*
 * Pages of the web that can be shown inside a page: known services only, each through the
 * address it gives for frames. Anything else becomes a card with its title.
 */

const YOUTUBE_ID = /^[\w-]{6,20}$/

/** The hosts a frame may show, without "www.". */
function hostOf(url: URL): string {
  return url.hostname.toLowerCase().replace(/^www\./, '')
}

function youtube(url: URL, host: string): string | null {
  const parts = url.pathname.split('/').filter(Boolean)
  const id =
    host === 'youtu.be'
      ? parts[0]
      : ['shorts', 'embed', 'live'].includes(parts[0] ?? '')
        ? parts[1]
        : url.searchParams.get('v')
  if (!id || !YOUTUBE_ID.test(id)) return null
  const from = parseInt(url.searchParams.get('t') ?? url.searchParams.get('start') ?? '', 10)
  return `https://www.youtube-nocookie.com/embed/${id}${from > 0 ? `?start=${from}` : ''}`
}

function googleMaps(url: URL): string | null {
  if (url.pathname.startsWith('/maps/embed')) return url.href
  const place = /^\/maps\/(?:place|search)\/([^/]+)/.exec(url.pathname)?.[1]
  const at = /@(-?[\d.]+,-?[\d.]+)/.exec(url.pathname)?.[1]
  let query = url.searchParams.get('q') ?? url.searchParams.get('query')
  if (!query && place) {
    try {
      query = decodeURIComponent(place.replaceAll('+', ' '))
    } catch {
      return null
    }
  }
  query ??= at ?? null
  return query ? `https://www.google.com/maps?q=${encodeURIComponent(query)}&output=embed` : null
}

function googleFile(url: URL, host: string): string | null {
  if (host === 'drive.google.com') {
    const id = /^\/file\/d\/([\w-]+)/.exec(url.pathname)?.[1] ?? url.searchParams.get('id')
    return id && /^[\w-]+$/.test(id) ? `https://drive.google.com/file/d/${id}/preview` : null
  }
  const file = /^\/(document|spreadsheets|presentation)\/d\/([\w-]+)/.exec(url.pathname)
  if (!file) return null
  return `https://docs.google.com/${file[1]}/d/${file[2]}/preview`
}

/** The address of the frame that shows a link, or null when its site is not a known one. */
export function embedAddress(link: string): string | null {
  let url: URL
  try {
    url = new URL(link.trim())
  } catch {
    return null
  }
  if (url.protocol !== 'https:' || url.username || url.password) return null
  const host = hostOf(url)
  if (['youtube.com', 'm.youtube.com', 'youtu.be', 'youtube-nocookie.com'].includes(host))
    return youtube(url, host)
  if (host === 'vimeo.com' || host === 'player.vimeo.com') {
    const id = /(\d{5,})/.exec(url.pathname)?.[1]
    return id ? `https://player.vimeo.com/video/${id}` : null
  }
  if (host === 'loom.com') {
    const id = /^\/(?:share|embed)\/([0-9a-f]+)/.exec(url.pathname)?.[1]
    return id ? `https://www.loom.com/embed/${id}` : null
  }
  if (host === 'figma.com' || host === 'embed.figma.com') {
    if (!/^\/(file|design|proto|board|slides)\//.test(url.pathname)) return null
    return `https://www.figma.com/embed?embed_host=syna&url=${encodeURIComponent(url.href)}`
  }
  if (host === 'google.com' && url.pathname.startsWith('/maps')) return googleMaps(url)
  if (host === 'maps.google.com') return googleMaps(url)
  if (host === 'drive.google.com' || host === 'docs.google.com') return googleFile(url, host)
  return null
}

/** The link as typed or pasted, made whole; null when it is not one of the web over https. */
export function webAddress(typed: string): string | null {
  const text = typed.trim()
  if (!text || /\s/.test(text)) return null
  try {
    const url = new URL(/^[a-z][a-z0-9+.-]*:/i.test(text) ? text : `https://${text}`)
    return url.protocol === 'https:' && url.hostname.includes('.') ? url.href : null
  } catch {
    return null
  }
}

/** The site of a link, as people name it. */
export function siteOf(link: string): string {
  try {
    return hostOf(new URL(link))
  } catch {
    return link
  }
}
