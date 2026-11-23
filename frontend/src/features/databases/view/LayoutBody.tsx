import { Suspense, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import type { Layout } from '../model/types'
import { TableView } from '../table/TableView'

const FormView = lazyWithRecovery(() =>
  import('../forms/FormView').then(({ FormView }) => ({ default: FormView })),
)
const BoardView = lazyWithRecovery(() =>
  import('../board/BoardView').then(({ BoardView }) => ({ default: BoardView })),
)
const ChartView = lazyWithRecovery(() =>
  import('../chart/ChartView').then(({ ChartView }) => ({ default: ChartView })),
)
const CalendarView = lazyWithRecovery(() =>
  import('../calendar/CalendarView').then(({ CalendarView }) => ({ default: CalendarView })),
)
const GalleryView = lazyWithRecovery(() =>
  import('../gallery/GalleryView').then(({ GalleryView }) => ({ default: GalleryView })),
)
const ListView = lazyWithRecovery(() =>
  import('../list/ListView').then(({ ListView }) => ({ default: ListView })),
)
const TimelineView = lazyWithRecovery(() =>
  import('../timeline/TimelineView').then(({ TimelineView }) => ({ default: TimelineView })),
)

/** The rows of the open view, in its layout. */
export function LayoutBody({
  layout,
  scroller,
  scrollWithPage,
  chartSettings,
}: {
  layout: Layout
  scroller: HTMLElement | null
  scrollWithPage?: boolean
  chartSettings?: { open: boolean; onClose: () => void; embedded?: boolean }
}) {
  return (
    <Suspense fallback={<ListLoading className="px-6" />}>
      <View
        layout={layout}
        scroller={scroller}
        scrollWithPage={scrollWithPage}
        chartSettings={chartSettings}
      />
    </Suspense>
  )
}

function View({
  layout,
  scroller,
  scrollWithPage,
  chartSettings,
}: Parameters<typeof LayoutBody>[0]) {
  const [tableScroller, setTableScroller] = useState<HTMLDivElement | null>(null)
  switch (layout) {
    case 'form':
      return <FormView />
    case 'board':
      return <BoardView />
    case 'list':
      return <ListView />
    case 'gallery':
      return <GalleryView />
    case 'calendar':
      return <CalendarView />
    case 'chart':
      return <ChartView {...chartSettings} />
    case 'timeline':
      return <TimelineView />
    default:
      return scrollWithPage ? (
        <div
          ref={setTableScroller}
          className="w-full min-w-0 overflow-x-auto overscroll-x-contain"
          data-database-table-scroller=""
        >
          <TableView scroller={scroller} horizontalScroller={tableScroller} />
        </div>
      ) : (
        <TableView scroller={scroller} />
      )
  }
}
