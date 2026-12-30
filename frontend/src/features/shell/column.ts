import { createContext, useContext, useLayoutEffect } from 'react'

/** The column of the lists and tools of a project: in the middle of a large screen. */
export const columnClass = 'mx-auto w-full max-w-(--column)'

/** Lets the content of a frame say the column it uses, for the header above to line up with it. */
export const FrameColumnContext = createContext<((className: string | null) => void) | null>(null)

/** Lines the header of the frame around up with this column, while it is shown. */
export function useFrameColumn(className: string | null) {
  const report = useContext(FrameColumnContext)
  useLayoutEffect(() => {
    if (!className || !report) return
    report(className)
    return () => report(null)
  }, [className, report])
}
