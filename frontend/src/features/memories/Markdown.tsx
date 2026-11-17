import { ImageOff } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import type { Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useTranslation } from 'react-i18next'
import { iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'

/*
 * Imported text is untrusted: raw HTML is dropped, link targets go through the
 * default URL filter of react-markdown (no javascript: and the like) and open
 * in a new tab without a referrer, and images are not loaded, so a source
 * cannot make the reader's browser call an address of its choosing.
 */
function ExternalLink({ href, children }: { href?: string; children?: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer nofollow"
      className="font-medium text-secondary-text underline decoration-secondary-text/40 underline-offset-2 hover:decoration-secondary-text"
    >
      {children}
    </a>
  )
}

function ImagePlaceholder({ alt }: { alt?: string }) {
  const { t } = useTranslation('memories')
  return (
    <span className="inline-flex items-center gap-1 rounded-xs bg-muted px-1.5 text-xs text-fg-muted">
      <ImageOff aria-hidden className={iconXs} />
      {alt ? t('markdown.imageNamed', { name: alt }) : t('markdown.image')}
    </span>
  )
}

const components: Components = {
  a: ({ href, children }) => <ExternalLink href={href}>{children}</ExternalLink>,
  img: ({ alt }) => <ImagePlaceholder alt={alt} />,
}

// Reading rhythm for rendered text: spacing between blocks, quiet tables and code.
const prose = cn(
  'text-md leading-relaxed text-fg break-words',
  '[&>*:first-child]:mt-0 [&_p]:mt-3 [&_ul]:mt-3 [&_ol]:mt-3 [&_pre]:mt-3 [&_blockquote]:mt-3 [&_table]:mt-3',
  '[&_ul]:list-disc [&_ol]:list-decimal [&_ul]:pl-5 [&_ol]:pl-5 [&_li]:mt-1 [&_li]:pl-0.5 [&_li::marker]:text-fg-subtle',
  '[&_h1]:mt-5 [&_h2]:mt-5 [&_h3]:mt-4 [&_h4]:mt-4 [&_h1,&_h2,&_h3,&_h4]:font-display [&_h1,&_h2,&_h3,&_h4]:font-semibold [&_h1,&_h2,&_h3,&_h4]:tracking-heading',
  '[&_h1]:text-xl [&_h2]:text-lg [&_h3]:text-md [&_h4]:text-md',
  '[&_strong]:font-semibold',
  '[&_code]:rounded-xs [&_code]:bg-muted [&_code]:px-1 [&_code]:py-px [&_code]:font-mono [&_code]:text-[0.92em]',
  '[&_pre]:overflow-x-auto [&_pre]:rounded-sm [&_pre]:bg-subtle [&_pre]:p-3 [&_pre]:text-sm [&_pre_code]:bg-transparent [&_pre_code]:p-0',
  '[&_blockquote]:border-l-2 [&_blockquote]:border-border-strong [&_blockquote]:pl-3 [&_blockquote]:text-fg-muted',
  '[&_hr]:my-5 [&_hr]:border-border',
  '[&_table]:block [&_table]:overflow-x-auto [&_table]:text-sm [&_th]:border-b [&_th]:border-border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_th]:font-semibold [&_td]:border-b [&_td]:border-border [&_td]:px-2 [&_td]:py-1',
)

/** Markdown from the memory, rendered as text and never as markup. */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn(prose, className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={components}>
        {children}
      </ReactMarkdown>
    </div>
  )
}
