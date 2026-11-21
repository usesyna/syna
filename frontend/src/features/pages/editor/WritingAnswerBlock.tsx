import { createReactBlockSpec } from '@blocknote/react'
import { useQuery } from '@tanstack/react-query'
import { useReferences } from './references'
import { MemoryCitationView } from './ReferenceChips'
import { readWritingAnswer } from './writingApi'

export const writingAnswerBlock = createReactBlockSpec(
  { type: 'writingAnswer', propSchema: {}, content: 'none' },
  {
    render: function WritingAnswer({ block }) {
      const pageId = useReferences()?.pageId
      const answer = useQuery({
        queryKey: ['page-writing-answer', pageId, block.id],
        queryFn: () => readWritingAnswer(pageId!, block.id),
        enabled: Boolean(pageId),
        retry: false,
        refetchInterval: 5_000,
      })

      if (answer.isError || !answer.data) return <span hidden data-writing-answer-hidden />
      return (
        <p className="bn-inline-content">
          {answer.data.map((node, index) => {
            if (node.type === 'hardBreak') return <br key={index} />
            if (node.type === 'memoryCitation') {
              const attrs = node.attrs as { itemId: string }
              return <MemoryCitationView key={index} itemId={attrs.itemId} />
            }
            return typeof node.text === 'string' ? node.text : null
          })}
        </p>
      )
    },
    toExternalHTML: () => <span hidden />,
  },
)
