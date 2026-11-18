import { describe, expect, it } from 'vitest'
import { clampCrop, initialCrop, moveCrop, placement, sourceRect } from './crop'

const landscape = { width: 1200, height: 800 }

describe('the square cut out of a photo', () => {
  it('starts in the middle, as wide as the shorter side', () => {
    const crop = initialCrop(landscape)
    expect(sourceRect(landscape, crop)).toEqual({ x: 200, y: 0, side: 800 })
  })

  it('never leaves the image, nor zooms past its limits', () => {
    expect(clampCrop(landscape, { x: 0, y: 9999, zoom: 1 })).toEqual({ x: 400, y: 400, zoom: 1 })
    expect(clampCrop(landscape, { x: 600, y: 400, zoom: 10 }).zoom).toBe(4)
    expect(clampCrop(landscape, { x: 600, y: 400, zoom: 0.2 }).zoom).toBe(1)
  })

  it('follows a drag in the direction of the finger', () => {
    const crop = { x: 600, y: 400, zoom: 2 }
    // The square is 400 pixels of the image, drawn 200 wide: one point of drag is two pixels.
    const moved = moveCrop(landscape, crop, 50, -20, 200)
    expect(moved).toEqual({ x: 500, y: 440, zoom: 2 })
  })

  it('places the image so that the square shows exactly the crop', () => {
    const shown = placement(landscape, { x: 600, y: 400, zoom: 2 }, 200)
    expect(shown).toEqual({ width: 600, height: 400, left: -200, top: -100 })
  })
})
