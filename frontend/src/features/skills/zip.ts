const CRC_TABLE = (() => {
  const table = new Uint32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    table[n] = c >>> 0
  }
  return table
})()

// Names Windows maps to a device, with any extension (`con.md` is `CON`), as the server
// checks the path of every file: a folder or a zip named so cannot be written there.
const WINDOWS_DEVICES = new Set([
  'con', 'prn', 'aux', 'nul', 'conin$', 'conout$',
  ...['com', 'lpt'].flatMap((port) => Array.from({ length: 10 }, (_, n) => `${port}${n}`)),
]) // prettier-ignore
const SEGMENT = /^[A-Za-z0-9_][A-Za-z0-9._-]*$/

/** A file or folder name every system writes as it is. */
export function portableSegment(segment: string): boolean {
  return (
    SEGMENT.test(segment) &&
    !segment.endsWith('.') &&
    !WINDOWS_DEVICES.has(segment.split('.')[0]!.toLowerCase())
  )
}

/** A path inside an archive whose every folder and file name is portable. */
export function portablePath(path: string): boolean {
  return path.split('/').every(portableSegment)
}

export function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff
  for (const byte of bytes) crc = CRC_TABLE[(crc ^ byte) & 0xff]! ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}

/** The bytes of a file: the decoded image of a data URI when `binary`, the UTF-8 text otherwise. */
function fileBytes(content: string, binary: boolean | undefined): Uint8Array {
  if (!binary) return new TextEncoder().encode(content)
  const raw = atob(content.slice(content.indexOf(',') + 1))
  return Uint8Array.from(raw, (char) => char.charCodeAt(0))
}

/**
 * A zip of skill files (text, or images as data URIs), stored without compression: skill files are small, and
 * this keeps the archive readable by every unzip without a library here.
 */
export function zipFiles(
  files: { path: string; content: string; binary?: boolean }[],
  date = new Date(),
): Blob {
  const encoder = new TextEncoder()
  const time = (date.getHours() << 11) | (date.getMinutes() << 5) | (date.getSeconds() >> 1)
  const day = ((date.getFullYear() - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate()
  const locals: Uint8Array[] = []
  const centrals: Uint8Array[] = []
  let offset = 0
  for (const file of files) {
    const name = encoder.encode(file.path)
    const data = fileBytes(file.content, file.binary)
    const crc = crc32(data)
    const local = new Uint8Array(30 + name.length)
    const view = new DataView(local.buffer)
    view.setUint32(0, 0x04034b50, true)
    view.setUint16(4, 20, true)
    view.setUint16(6, 0x0800, true) // names in UTF-8
    view.setUint16(8, 0, true) // stored
    view.setUint16(10, time, true)
    view.setUint16(12, day, true)
    view.setUint32(14, crc, true)
    view.setUint32(18, data.length, true)
    view.setUint32(22, data.length, true)
    view.setUint16(26, name.length, true)
    local.set(name, 30)
    locals.push(local, data)

    const central = new Uint8Array(46 + name.length)
    const entry = new DataView(central.buffer)
    entry.setUint32(0, 0x02014b50, true)
    entry.setUint16(4, 20, true)
    entry.setUint16(6, 20, true)
    entry.setUint16(8, 0x0800, true)
    entry.setUint16(10, 0, true)
    entry.setUint16(12, time, true)
    entry.setUint16(14, day, true)
    entry.setUint32(16, crc, true)
    entry.setUint32(20, data.length, true)
    entry.setUint32(24, data.length, true)
    entry.setUint16(28, name.length, true)
    entry.setUint32(42, offset, true)
    central.set(name, 46)
    centrals.push(central)
    offset += local.length + data.length
  }
  const size = centrals.reduce((sum, part) => sum + part.length, 0)
  const end = new Uint8Array(22)
  const tail = new DataView(end.buffer)
  tail.setUint32(0, 0x06054b50, true)
  tail.setUint16(8, files.length, true)
  tail.setUint16(10, files.length, true)
  tail.setUint32(12, size, true)
  tail.setUint32(16, offset, true)
  return new Blob([...locals, ...centrals, end] as BlobPart[], { type: 'application/zip' })
}
