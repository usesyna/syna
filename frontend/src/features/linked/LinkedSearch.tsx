import { ArrowUpRight } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Input } from '@/components/ui/Input'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { useLinkedSearch } from './api'
import { useServer } from './context'
import { LinkedTrouble } from './LinkedTrouble'
import { linkedPaths, resultThere } from './paths'

/** Search inside one linked server. The words go to it when they are sent, not at every key. */
export function LinkedSearch() {
  const { t } = useTranslation('linked')
  const server = useServer()
  const [params, setParams] = useSearchParams()
  const words = params.get('q')?.trim() ?? ''
  const [text, setText] = useState(words)
  // Going back in the history changes the words too.
  const [shown, setShown] = useState(words)
  if (shown !== words) {
    setShown(words)
    setText(words)
  }
  const results = useLinkedSearch(server.id, words)
  usePageTitle({ label: server.name, href: linkedPaths.home(server.id) }, t('tabs.search'))
  const hits = results.data?.pages.flatMap((page) => page.hits) ?? []
  return (
    <>
      <form
        role="search"
        className="flex max-w-140 gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          setParams(text.trim() ? { q: text.trim() } : {})
        }}
      >
        <Input
          type="search"
          autoFocus
          aria-label={t('search.label', { name: server.name })}
          placeholder={t('search.label', { name: server.name })}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <Button type="submit" variant="primary">
          {t('search.action')}
        </Button>
      </form>
      <div className="mt-5">
        {!words ? (
          <p className="max-w-(--measure) text-sm text-fg-muted">
            {t('search.lead', { name: server.name })}
          </p>
        ) : results.isError ? (
          <LinkedTrouble
            server={server}
            error={results.error}
            onRetry={() => void results.refetch()}
          />
        ) : !results.data ? (
          <ListLoading rows={5} />
        ) : hits.length ? (
          <>
            <ul className="divide-y divide-border">
              {hits.map((hit) => (
                <li key={hit.item_id} className="py-3">
                  {hit.page_id ? (
                    <Link
                      to={linkedPaths.page(server.id, hit.page_id)}
                      className="font-semibold hover:underline"
                    >
                      {hit.title || t('untitled')}
                    </Link>
                  ) : (
                    <a
                      href={resultThere(server, hit)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-semibold hover:underline"
                    >
                      {hit.title || t('untitled')}
                      <ArrowUpRight aria-hidden className="size-3.5 text-fg-subtle" />
                    </a>
                  )}
                  <p className="mt-0.5 line-clamp-2 text-sm wrap-anywhere text-fg-muted">
                    {hit.snippet.map((part, index) =>
                      part.match ? (
                        <mark key={index} className="rounded-xs bg-accent-soft text-fg">
                          {part.text}
                        </mark>
                      ) : (
                        part.text
                      ),
                    )}
                  </p>
                  <p className="mt-0.5 text-xs text-fg-subtle">
                    {[server.name, hit.workspace_name, hit.project_name]
                      .filter(Boolean)
                      .join(' · ')}
                  </p>
                </li>
              ))}
            </ul>
            {results.hasNextPage ? (
              <Button
                size="sm"
                className="mt-3"
                loading={results.isFetchingNextPage}
                onClick={() => void results.fetchNextPage()}
              >
                {t('more')}
              </Button>
            ) : null}
          </>
        ) : (
          <EmptyState
            title={t('search.none', { words })}
            description={t('search.noneBody', { name: server.name })}
          />
        )}
      </div>
    </>
  )
}
