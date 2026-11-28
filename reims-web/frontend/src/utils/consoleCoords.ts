export interface RectLike {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Compute normalized [0, 1] coordinates within an `object-contain` image,
 * excluding any letterbox/pillarbox margins around the rendered frame.
 */
export function computeNormalizedImageCoords(
  clientX: number,
  clientY: number,
  rect: RectLike,
  naturalWidth: number,
  naturalHeight: number
): { x: number; y: number } {
  if (rect.width <= 0 || rect.height <= 0) {
    return { x: 0.5, y: 0.5 };
  }

  let renderedWidth = rect.width;
  let renderedHeight = rect.height;
  let offsetX = 0;
  let offsetY = 0;

  if (naturalWidth > 0 && naturalHeight > 0) {
    const rectRatio = rect.width / rect.height;
    const imgRatio = naturalWidth / naturalHeight;
    if (imgRatio > rectRatio) {
      renderedWidth = rect.width;
      renderedHeight = rect.width / imgRatio;
      offsetY = (rect.height - renderedHeight) / 2;
    } else {
      renderedHeight = rect.height;
      renderedWidth = rect.height * imgRatio;
      offsetX = (rect.width - renderedWidth) / 2;
    }
  }

  const x = Math.max(0, Math.min(1, (clientX - rect.left - offsetX) / renderedWidth));
  const y = Math.max(0, Math.min(1, (clientY - rect.top - offsetY) / renderedHeight));
  return { x, y };
}
