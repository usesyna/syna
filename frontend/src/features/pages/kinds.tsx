import { CodeXml, FileText, Presentation, Rows3, Table2 } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { PageKind } from './api'

/** One icon per kind of page, the same in the tree, the trash and the dialogs. */
export const KIND_ICONS: Record<PageKind, LucideIcon> = {
  doc: FileText,
  html: CodeXml,
  database: Table2,
  whiteboard: Presentation,
  row: Rows3,
}
