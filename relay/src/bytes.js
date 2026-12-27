/** Bytes as text and back, in the base64url of Web Push. */

export function encode(bytes) {
  let text = ''
  for (const byte of new Uint8Array(bytes)) text += String.fromCharCode(byte)
  return btoa(text).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

/** Throws when the text is not base64url. */
export function decode(text) {
  if (!/^[A-Za-z0-9_-]*$/.test(text)) throw new Error('Not base64url')
  return Uint8Array.from(atob(text.replaceAll('-', '+').replaceAll('_', '/')), (c) =>
    c.charCodeAt(0),
  )
}

export const utf8 = (text) => new TextEncoder().encode(text)
export const json = (value) => encode(utf8(JSON.stringify(value)))
export const parse = (text) => JSON.parse(new TextDecoder().decode(decode(text)))
