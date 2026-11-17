export interface Throttled {
  (): void
  /** Runs a call that is waiting, now. */
  flush: () => void
  /** Drops a call that is waiting. */
  cancel: () => void
}

/**
 * Runs `run` at most once every `ms`: the first call at once, the calls that
 * follow once, at the end of the interval, so the last state always goes out.
 */
export function throttle(run: () => void, ms: number): Throttled {
  let timer: ReturnType<typeof setTimeout> | null = null
  let last = -Infinity
  const fire = () => {
    timer = null
    last = Date.now()
    run()
  }
  const call = () => {
    if (timer) return
    const wait = last + ms - Date.now()
    if (wait <= 0) fire()
    else timer = setTimeout(fire, wait)
  }
  call.flush = () => {
    if (!timer) return
    clearTimeout(timer)
    fire()
  }
  call.cancel = () => {
    if (timer) clearTimeout(timer)
    timer = null
  }
  return call
}
