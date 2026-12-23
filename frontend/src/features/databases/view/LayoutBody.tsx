import { Suspense, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import { cn } from '@/lib/cn'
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
const FeedView = lazyWithRecovery(() =>
  import('../feed/FeedView').then(({ FeedView }) => ({ default: FeedView })),
)
const ListView = lazyWithRecovery(() =>
  import('../list/ListView').then(({ ListView }) => ({ default: ListView })),
)
const MapView = lazyWithRecovery(() =>
  import('../map/MapView').then(({ MapView }) => ({ default: MapView })),
)
const TimelineView = lazyWithRecovery(() =>
  import('../timeline/TimelineView').then(({ TimelineView }) => ({ default: TimelineView })),
)

/** The rows of the open view, in its layout. */
export function LayoutBody({
  layout,
  scroller,
  chartSettings,
  embeddedScroll = false,
}: {
  layout: Layout
  scroller: HTMLElement | null
  embeddedScroll?: boolean
  chartSettings?: { open: boolean; onClose: () => void; embedded?: boolean }
}) {
  return (
    <Suspense fallback={<ListLoading className="px-6" />}>
      <View
        layout={layout}
        scroller={scroller}
        chartSettings={chartSettings}
        embeddedScroll={embeddedScroll}
      />
    </Suspense>
  )
}

function View({
  layout,
  scroller,
  chartSettings,
  embeddedScroll,
}: Parameters<typeof LayoutBody>[0]) {
  const [tableScroller, setTableScroller] = useState<HTMLDivElement | null>(null)
  switch (layout) {
    case 'form':
      return <FormView />
    case 'board':
      return <BoardView scroller={scroller} />
    case 'list':
      return <ListView scroller={scroller} />
    case 'gallery':
      return <GalleryView />
    case 'feed':
      return <FeedView />
    case 'calendar':
      return <CalendarView />
    case 'chart':
      return <ChartView {...chartSettings} />
    case 'map':
      return <MapView />
    case 'timeline':
      return <TimelineView />
    default:
      return (
        <div
          ref={setTableScroller}
          className={cn(
            'w-full min-w-0',
            !embeddedScroll && 'overflow-x-auto overscroll-x-contain',
          )}
          data-database-table-scroller=""
        >
          <TableView
            scroller={scroller}
            horizontalScroller={embeddedScroll ? scroller : tableScroller}
          />
        </div>
      )
  }
}
