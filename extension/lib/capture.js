// Grabbing the visible tab and cutting the board out of it.

import { rgbaToRgb } from "./imgproc.js";

// Chrome allows about two captureVisibleTab calls per second.
const MIN_GAP_MS = 520;

export class TabCapture {
  constructor() {
    this.last = 0;
    this.chain = Promise.resolve();
  }

  /** ImageBitmap of the visible part of the window's active tab. */
  grab(windowId) {
    const run = this.chain.then(async () => {
      const wait = this.last + MIN_GAP_MS - Date.now();
      if (wait > 0) await new Promise((r) => setTimeout(r, wait));
      this.last = Date.now();
      let dataUrl;
      try {
        dataUrl = await chrome.tabs.captureVisibleTab(windowId, { format: "png" });
      } finally {
        this.last = Date.now();
      }
      const blob = await (await fetch(dataUrl)).blob();
      return createImageBitmap(blob);
    });
    this.chain = run.catch(() => {});
    return run;
  }

  /** Milliseconds until the next capture is allowed. */
  get cooldown() {
    return Math.max(0, this.last + MIN_GAP_MS - Date.now());
  }
}

/** RGB pixels of ``rect`` ([x, y, w, h] in bitmap pixels). */
export function bitmapRegion(bitmap, rect) {
  const [x, y, w, h] = rect.map((v) => Math.round(v));
  const canvas = new OffscreenCanvas(Math.max(1, w), Math.max(1, h));
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bitmap, x, y, w, h, 0, 0, w, h);
  return rgbaToRgb(ctx.getImageData(0, 0, Math.max(1, w), Math.max(1, h)));
}

/** RGB image -> PNG Blob (debug images, thumbnails). */
export async function imageToBlob(img) {
  const canvas = new OffscreenCanvas(img.width, img.height);
  const ctx = canvas.getContext("2d");
  const data = new ImageData(img.width, img.height);
  for (let i = 0, j = 0; i < img.data.length; i += 3, j += 4) {
    data.data[j] = img.data[i];
    data.data[j + 1] = img.data[i + 1];
    data.data[j + 2] = img.data[i + 2];
    data.data[j + 3] = 255;
  }
  ctx.putImageData(data, 0, 0);
  return canvas.convertToBlob({ type: "image/png" });
}
