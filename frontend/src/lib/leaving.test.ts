import { expect, it } from 'vitest'
import { warnUntilSaved } from './leaving'

function pending() {
  let resolve!: () => void
  let reject!: (error: Error) => void
  const promise = new Promise<void>((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

function leaving() {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

it('asks before leaving until the last change is saved, or refused', async () => {
  const first = pending()
  const second = pending()
  expect(leaving()).toBe(false)
  warnUntilSaved(first.promise)
  warnUntilSaved(second.promise)
  expect(leaving()).toBe(true)
  first.resolve()
  await first.promise
  expect(leaving()).toBe(true)
  second.reject(new Error('refused'))
  await second.promise.catch(() => undefined)
  expect(leaving()).toBe(false)
})
