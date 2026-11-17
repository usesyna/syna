import { File, FileArchive, FileCode, FileImage, FileSpreadsheet, FileText } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { createElement } from 'react'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import type { FileKind } from './limits'

const ICONS: Record<FileKind, LucideIcon> = {
  pdf: FileText,
  docx: FileText,
  markdown: FileText,
  text: FileText,
  html: FileCode,
  csv: FileSpreadsheet,
  image: FileImage,
  archive: FileArchive,
  other: File,
}

/** The glyph of a kind of file. */
export function FileKindIcon({ kind, className }: { kind: FileKind; className?: string }) {
  return createElement(ICONS[kind], { 'aria-hidden': true, className: cn(iconSm, className) })
}
