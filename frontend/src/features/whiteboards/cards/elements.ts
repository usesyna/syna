import { convertToExcalidrawElements, restoreElements } from '@excalidraw/excalidraw'
import type { ExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import { cardLink, cardOf } from './links'
import type { CardKind, CardTarget } from './links'
import { CARD_SIZE } from './state'

/** A new card for a target, centred on a point of the scene. */
export function newCardElement(target: CardTarget, center: { x: number; y: number }) {
  const [element] = restoreElements(
    [
      {
        type: 'embeddable',
        x: center.x - CARD_SIZE.width / 2,
        y: center.y - CARD_SIZE.height / 2,
        width: CARD_SIZE.width,
        height: CARD_SIZE.height,
        // The card draws its own surface; the canvas draws nothing under it.
        strokeColor: 'transparent',
        backgroundColor: 'transparent',
        strokeWidth: 1,
        roughness: 0,
        roundness: { type: 3 },
        link: cardLink(target),
        customData: { syna: { kind: target.kind, id: target.id } },
      } as unknown as ExcalidrawElement,
    ],
    null,
  )
  return element!
}

/**
 * The scene as a picture shows it to anyone: a card becomes a plain rounded
 * shape with the name of its kind, never its title, and arrows keep their
 * place. For the stored preview and the downloaded image.
 */
export function withNeutralCards(
  elements: readonly ExcalidrawElement[],
  kindName: (kind: CardKind) => string,
): ExcalidrawElement[] {
  const shown: ExcalidrawElement[] = []
  for (const element of elements) {
    const card = cardOf(element as Parameters<typeof cardOf>[0])
    if (!card && element.type !== 'embeddable') {
      shown.push(element)
      continue
    }
    shown.push(
      ...convertToExcalidrawElements([
        {
          type: 'rectangle',
          id: element.id,
          x: element.x,
          y: element.y,
          width: element.width,
          height: element.height,
          angle: element.angle,
          strokeColor: '#c9c4ba',
          backgroundColor: '#f7f5f0',
          fillStyle: 'solid',
          strokeWidth: 1,
          roughness: 0,
          roundness: { type: 3 },
          label: card
            ? {
                text: kindName(card.kind),
                fontSize: Math.max(14, Math.min(20, element.height / 6)),
                strokeColor: '#78736a',
              }
            : undefined,
        },
      ]),
    )
  }
  return shown
}
