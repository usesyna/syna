import { crc32 } from 'node:zlib'

/*
 * Documents and archives for the end-to-end suite, built here so that no
 * fixture file is checked in.
 */

type Entries = Record<string, string | Buffer>

/** A ZIP archive with every entry stored as it is: enough for the importer to read. */
export function zip(entries: Entries): Buffer {
  const parts: Buffer[] = []
  const directory: Buffer[] = []
  let offset = 0
  for (const [name, content] of Object.entries(entries)) {
    const data = Buffer.isBuffer(content) ? content : Buffer.from(content)
    const path = Buffer.from(name)
    const checksum = crc32(data)

    const local = Buffer.alloc(30)
    local.writeUInt32LE(0x04034b50, 0)
    local.writeUInt16LE(20, 4)
    local.writeUInt16LE(0x0800, 6) // names are UTF-8
    local.writeUInt32LE(checksum, 14)
    local.writeUInt32LE(data.length, 18)
    local.writeUInt32LE(data.length, 22)
    local.writeUInt16LE(path.length, 26)
    parts.push(local, path, data)

    const entry = Buffer.alloc(46)
    entry.writeUInt32LE(0x02014b50, 0)
    entry.writeUInt16LE(20, 4)
    entry.writeUInt16LE(20, 6)
    entry.writeUInt16LE(0x0800, 8)
    entry.writeUInt32LE(checksum, 16)
    entry.writeUInt32LE(data.length, 20)
    entry.writeUInt32LE(data.length, 24)
    entry.writeUInt16LE(path.length, 28)
    entry.writeUInt32LE(offset, 42)
    directory.push(entry, path)

    offset += local.length + path.length + data.length
  }
  const central = Buffer.concat(directory)
  const end = Buffer.alloc(22)
  end.writeUInt32LE(0x06054b50, 0)
  end.writeUInt16LE(Object.keys(entries).length, 8)
  end.writeUInt16LE(Object.keys(entries).length, 10)
  end.writeUInt32LE(central.length, 12)
  end.writeUInt32LE(offset, 16)
  return Buffer.concat([...parts, central, end])
}

/** A one-page PDF. With no text it is what a scan looks like to a text reader. */
export function pdf(text: string): Buffer {
  const stream = text ? `BT /F1 18 Tf 72 720 Td (${text}) Tj ET` : ''
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ]
  let out = '%PDF-1.4\n'
  const offsets: number[] = []
  objects.forEach((body, index) => {
    offsets.push(out.length)
    out += `${index + 1} 0 obj\n${body}\nendobj\n`
  })
  const xref = out.length
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  for (const offset of offsets) out += `${String(offset).padStart(10, '0')} 00000 n \n`
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`
  return Buffer.from(out)
}

const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

/** A small Obsidian vault: wiki links, an embed, a missing link, an image and a hidden folder. */
export function obsidianVault(): Buffer {
  return zip({
    'Vault/Welcome.md':
      '---\ntags: [onboarding]\n---\n# Welcome\n\nStart with [[Team handbook]] and see ![[Roadmap]].\n\n![[logo.png]]\n',
    'Vault/Team handbook.md':
      '# Team handbook\n\nWe work in **small teams**. Link: [[Welcome]].\n\n- Standup at 9:30\n',
    'Vault/Roadmap.md': '# Roadmap\n\n- [ ] Import flow\n- [x] Uploads\n',
    'Vault/Projects/Atlas/Kickoff.md': '# Kickoff\n\nSee [[Missing page]].\n',
    'Vault/attachments/logo.png': PNG,
    'Vault/.obsidian/app.json': '{}',
  })
}

const PLAN = '1a2b3c4d5e6f40718293a4b5c6d7e8f9'
const NOTES = 'aabbccddeeff00112233445566778899'
const TASKS = '99887766554433221100ffeeddccbbaa'

/** A Notion export as Notion writes it: hashes in every name, a table as CSV, an image. */
export function notionExport(): Buffer {
  return zip({
    [`Export-0001/Product plan ${PLAN}.md`]: `# Product plan\n\nSee the [Meeting notes](Product%20plan%20${PLAN}/Meeting%20notes%20${NOTES}.md).\n\n![Cover](Product%20plan%20${PLAN}/cover.png)\n`,
    [`Export-0001/Product plan ${PLAN}/Meeting notes ${NOTES}.md`]:
      '# Meeting notes\n\n- Decide the pricing\n',
    [`Export-0001/Product plan ${PLAN}/cover.png`]: PNG,
    [`Export-0001/Tasks ${TASKS}.csv`]:
      'Name,Status\nShip import,In progress\nWrite docs,Not started\n',
    [`Export-0001/Tasks ${TASKS}/Ship import 0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f.md`]:
      '# Ship import\n\nOwner: Ada\n',
  })
}
