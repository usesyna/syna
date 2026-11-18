/**
 * The square cut out of a photo, independent of how large it is drawn: the
 * point of the image at its centre and the zoom. At zoom 1 the square is as
 * wide as the shorter side of the image; at zoom 4, a quarter of it.
 */
export interface Crop {
  /** The centre of the square, in pixels of the image. */
  x: number
  y: number
  zoom: number
}

export interface Size {
  width: number
  height: number
}

export const MIN_ZOOM = 1
export const MAX_ZOOM = 4
/** The side of the photo that is sent, in pixels. */
export const OUTPUT_SIZE = 512

/** Half the side of the square, in pixels of the image. */
export function halfSide(image: Size, zoom: number): number {
  return Math.min(image.width, image.height) / (2 * zoom)
}

/** The crop moved and zoomed back inside the image. */
export function clampCrop(image: Size, crop: Crop): Crop {
  const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, crop.zoom))
  const half = halfSide(image, zoom)
  return {
    zoom,
    x: Math.min(image.width - half, Math.max(half, crop.x)),
    y: Math.min(image.height - half, Math.max(half, crop.y)),
  }
}

/** The middle of the image, as wide as it can be. */
export function initialCrop(image: Size): Crop {
  return { x: image.width / 2, y: image.height / 2, zoom: MIN_ZOOM }
}

/** The crop after the image was dragged by `dx`, `dy` on a square `side` pixels wide. */
export function moveCrop(image: Size, crop: Crop, dx: number, dy: number, side: number): Crop {
  const scale = side / (2 * halfSide(image, crop.zoom))
  return clampCrop(image, { ...crop, x: crop.x - dx / scale, y: crop.y - dy / scale })
}

/** The part of the image the square shows: what is drawn on the canvas. */
export function sourceRect(image: Size, crop: Crop) {
  const half = halfSide(image, crop.zoom)
  return { x: crop.x - half, y: crop.y - half, side: 2 * half }
}

/** How to draw the image so that the square of `side` pixels shows the crop (CSS). */
export function placement(image: Size, crop: Crop, side: number) {
  const source = sourceRect(image, crop)
  const scale = side / source.side
  return {
    width: image.width * scale,
    height: image.height * scale,
    left: -source.x * scale,
    top: -source.y * scale,
  }
}
