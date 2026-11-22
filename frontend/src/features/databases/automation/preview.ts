import { createContext } from 'react'
import type { PreviewRow } from './rules'

export const EMPTY_AUTOMATION_PREVIEW: ReadonlyMap<string, PreviewRow> = new Map()
export const AutomationPreviewContext = createContext(EMPTY_AUTOMATION_PREVIEW)
