import { OUTPUT_SIZE, sourceRect } from './crop'
import type { Crop } from './crop'

/**
 * The image of a file, decoded by the browser; rejects when it cannot read it. Its
 * address lives until the caller revokes it (`URL.revokeObjectURL(image.src)`).
 */
export async function decodeImage(file: Blob): Promise<HTMLImageElement> {
  const url = URL.createObjectURL(file)
  const image = new Image()
  image.src = url
  try {
    await image.decode()
  } catch (error) {
    URL.revokeObjectURL(url)
    throw error
  }
  if (!image.naturalWidth || !image.naturalHeight) {
    URL.revokeObjectURL(url)
    throw new Error('Empty image')
  }
  return image
}

function toBlob(canvas: HTMLCanvasElement, type: string, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, type, quality))
}

/**
 * The crop drawn on a 512 × 512 canvas: WebP where the browser encodes it, JPEG
 * otherwise. Drawing keeps only the pixels, never the camera's metadata.
 */
export async function encodeCrop(image: HTMLImageElement, crop: Crop): Promise<Blob> {
  const canvas = document.createElement('canvas')
  canvas.width = OUTPUT_SIZE
  canvas.height = OUTPUT_SIZE
  const context = canvas.getContext('2d')
  if (!context) throw new Error('No canvas')
  const draw = () => {
    const source = sourceRect({ width: image.naturalWidth, height: image.naturalHeight }, crop)
    context.imageSmoothingQuality = 'high'
    context.drawImage(
      image,
      source.x,
      source.y,
      source.side,
      source.side,
      0,
      0,
      OUTPUT_SIZE,
      OUTPUT_SIZE,
    )
  }
  draw()
  const webp = await toBlob(canvas, 'image/webp', 0.86)
  // A browser that cannot encode WebP answers with a PNG.
  if (webp?.type === 'image/webp') return webp
  // JPEG has no transparency: what was transparent becomes white rather than black.
  context.fillStyle = '#ffffff'
  context.fillRect(0, 0, OUTPUT_SIZE, OUTPUT_SIZE)
  draw()
  const jpeg = await toBlob(canvas, 'image/jpeg', 0.88)
  if (!jpeg) throw new Error('No image')
  return jpeg
}
