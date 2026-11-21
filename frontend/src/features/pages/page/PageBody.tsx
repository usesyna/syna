import { lazy, Suspense } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import type { Workspace } from '@/api/hooks'
import { PageReferencesProvider } from '../editor/references'

const CollaborativeEditor = lazy(() => import('../editor/CollaborativeEditor'))

type PageBodyProps = ComponentProps<typeof CollaborativeEditor> & {
  workspace: Workspace
  fallback: ReactNode
  className?: string
}

export function PageBody({ workspace, fallback, className, ...editor }: PageBodyProps) {
  return (
    <PageReferencesProvider pageId={editor.pageId} workspace={workspace} canEdit={editor.canEdit}>
      <div className={className}>
        <Suspense fallback={fallback}>
          <CollaborativeEditor {...editor} />
        </Suspense>
      </div>
    </PageReferencesProvider>
  )
}
