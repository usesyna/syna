import { Suspense } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import type { ComponentProps, ReactNode } from 'react'
import type { Workspace } from '@/api/hooks'
import { PageReferencesProvider } from '../editor/references'

const CollaborativeEditor = lazyWithRecovery(() => import('../editor/CollaborativeEditor'))

type PageBodyProps = ComponentProps<typeof CollaborativeEditor> & {
  workspace: Workspace
  fallback: ReactNode
  className?: string
  // Shown instead of the live editor, as a redacted snapshot.
  replacement?: ReactNode
}

export function PageBody({
  workspace,
  fallback,
  className,
  replacement,
  ...editor
}: PageBodyProps) {
  return (
    <PageReferencesProvider pageId={editor.pageId} workspace={workspace} canEdit={editor.canEdit}>
      <div className={className}>
        {replacement ?? (
          <Suspense fallback={fallback}>
            <CollaborativeEditor {...editor} fallback={fallback} />
          </Suspense>
        )}
      </div>
    </PageReferencesProvider>
  )
}
