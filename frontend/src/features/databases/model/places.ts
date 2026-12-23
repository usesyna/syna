/* A place is text with its coordinates at the end once they are known: `Name (45.07, 7.68)`. */

const NUMBER = '[+-]?\\d{1,3}(?:\\.\\d{1,15})?'
const PLACE = new RegExp(`^(.*?)(?:^|(?<=\\s))\\((${NUMBER}), ?(${NUMBER})\\)$`)

export interface Place {
  name: string
  lat: number | null
  lng: number | null
}

export function parsePlace(value: unknown): Place | null {
  if (typeof value !== 'string' || !value.trim()) return null
  const found = PLACE.exec(value.trim())
  if (!found) return { name: value.trim(), lat: null, lng: null }
  const [lat, lng] = [Number(found[2]), Number(found[3])]
  if (Math.abs(lat) > 90 || Math.abs(lng) > 180) return { name: value.trim(), lat: null, lng: null }
  return { name: found[1]!.trim(), lat, lng }
}

export function placeText(name: string, lat: number, lng: number): string {
  return `${name.trim()} (${lat.toFixed(5)}, ${lng.toFixed(5)})`.trim()
}

/** What people read of a place: its name, else its coordinates. */
export function placeLabel(value: unknown): string {
  const place = parsePlace(value)
  if (!place) return ''
  return place.name || `${place.lat}, ${place.lng}`
}
