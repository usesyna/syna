import { useContext } from 'react'
import type { Project } from '@/api/hooks'
import { ShellPageContext } from '@/features/shell/WorkspaceContext'

export type GalleryKind = 'page' | 'database'
export interface GalleryParent {
  id: string
  title: string
  level_rank: number
}

export type OpenGallery = (kind: GalleryKind, project: Project, parent?: GalleryParent) => void

const noGallery: OpenGallery = () => undefined

export function useOpenTemplateGallery() {
  return useContext(ShellPageContext)?.openGallery ?? noGallery
}
