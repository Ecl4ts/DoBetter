// Notification sounds from the bundled set (the same files as the desktop app).

export class Sounds {
  constructor(urlFor) {
    this.urlFor = urlFor;
    this.cache = new Map();
  }

  _audio(key) {
    let audio = this.cache.get(key);
    if (!audio) {
      audio = new Audio(this.urlFor(`sounds/${key}.wav`));
      audio.preload = "auto";
      this.cache.set(key, audio);
    }
    return audio;
  }

  preload(key) {
    if (key && key !== "none") this._audio(key);
  }

  play(key, volume = 80) {
    if (!key || key === "none") return;
    try {
      const audio = this._audio(key);
      audio.volume = Math.max(0, Math.min(1, volume / 100));
      audio.currentTime = 0;
      audio.play().catch(() => {});
    } catch {
      // A missing file or blocked audio must never break the panel.
    }
  }
}
