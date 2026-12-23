/*
 * Blocks drawn from the page around them, which store nothing: `tableOfContents` lists its
 * headings and `breadcrumb` the pages above it.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { ChevronRight } from 'lucide-react'
import { Fragment, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { usePage } from '../api'
import { pagePaths } from '../paths'
import { headingsOf } from './headings'
import type { HeadingLike } from './headings'
import { useReferences } from './references'
import { revealBlock } from './TabsBlock'

export const tableOfContentsBlockSpec = createReactBlockSpec(
  { type: 'tableOfContents', propSchema: {}, content: 'none' },
  {
    render: function TableOfContentsRender({ editor }) {
      const [headings, setHeadings] = useState(() => headingsOf(editor.document as HeadingLike[]))
      useEffect(() => {
        const read = () => {
          const next = headingsOf(editor.document as HeadingLike[])
          setHeadings((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next))
        }
        read()
        return editor.onChange(read)
      }, [editor])
      return (
        <Outline
          headings={headings}
          onChoose={(id) => {
            revealBlock(id)
            // Once the tab that holds it is shown.
            requestAnimationFrame(() => {
              const target = editor.domElement?.querySelector(`[data-id="${CSS.escape(id)}"]`)
              target?.scrollIntoView({ behavior: 'smooth', block: 'start' })
            })
          }}
        />
      )
    },
    toExternalHTML: () => <p />,
  },
)

export function Outline({
  headings,
  onChoose,
}: {
  headings: { id: string; text: string; level: number }[]
  onChoose: (id: string) => void
}) {
  const { t } = useTranslation('pages')
  const top = Math.min(...headings.map((heading) => heading.level))
  return (
    <nav aria-label={t('outline.label')} contentEditable={false} className="w-full py-1">
      {headings.length ? (
        <ul className="m-0 grid list-none gap-px p-0">
          {headings.map((heading) => (
            <li key={heading.id} style={{ paddingLeft: (heading.level - top) * 20 }}>
              <button
                type="button"
                onClick={() => onChoose(heading.id)}
                className="-mx-2 max-w-full cursor-pointer truncate rounded-sm px-2 py-1 text-left text-sm text-fg-muted hover:bg-subtle hover:text-fg"
              >
                {heading.text}
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="py-1 text-sm text-fg-subtle">{t('outline.empty')}</p>
      )}
    </nav>
  )
}

export const breadcrumbBlockSpec = createReactBlockSpec(
  { type: 'breadcrumb', propSchema: {}, content: 'none' },
  {
    render: function BreadcrumbRender() {
      return <Breadcrumb />
    },
    toExternalHTML: () => <p />,
  },
)

function Breadcrumb() {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const page = usePage(references?.pageId)
  if (!references || !page.data)
    return <p className="py-1 text-sm text-fg-subtle">{t('breadcrumb.label')}</p>
  const { workspace } = references
  return (
    <nav aria-label={t('breadcrumb.label')} contentEditable={false} className="w-full py-1">
      <ol className="m-0 flex list-none flex-wrap items-center gap-1 p-0 text-sm text-fg-muted">
        {page.data.breadcrumbs.map((above) => (
          <Fragment key={above.id}>
            <li className="min-w-0">
              <Link
                to={pagePaths.page(workspace.slug, '-', above.id)}
                className="rounded-xs text-fg-muted no-underline hover:text-fg hover:underline"
              >
                {above.icon ? <span aria-hidden>{above.icon} </span> : null}
                {above.title || t('untitled')}
              </Link>
            </li>
            <li aria-hidden>
              <ChevronRight className="size-3.5 text-fg-subtle" />
            </li>
          </Fragment>
        ))}
        <li aria-current="page" className="font-medium text-fg">
          {page.data.title || t('untitled')}
        </li>
      </ol>
    </nav>
  )
}
