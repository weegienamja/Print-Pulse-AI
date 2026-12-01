/** Maintain a small playout buffer using the printer's observed media clock. */
export function bufferCamera(
  video: HTMLVideoElement,
  report: (seconds: number, buffering: boolean) => void,
  fail: () => void,
) {
  const opened = performance.now();
  const clamp = (n: number, low: number, high: number) => Math.min(high, Math.max(low, n));
  let warming = true, playingRequest = false, started = false;
  let target = 4, mediaRate = 1;
  let lastMeasure = 0, previousEnd = 0, lastData = opened, newest = 0;

  const tick = window.setInterval(() => {
    const now = performance.now(), ranges = video.buffered;
    if (ranges.length) {
      const end = ranges.end(ranges.length - 1);
      if (end > newest) {
        newest = end;
        lastData = now;
      }
      if (!lastMeasure) {
        lastMeasure = now;
        previousEnd = end;
      }
      if (now - lastMeasure >= 6000) {
        const rate = (end - previousEnd) * 1000 / (now - lastMeasure);
        if (rate > 0.3 && rate < 2) mediaRate = 0.65 * mediaRate + 0.35 * rate;
        previousEnd = end;
        lastMeasure = now;
      }

      let ahead = 0;
      for (let i = 0; i < ranges.length; i++) {
        const start = ranges.start(i), stop = ranges.end(i);
        if (video.currentTime >= start - 0.05 && video.currentTime <= stop) {
          ahead = Math.max(0, stop - video.currentTime);
          if (!warming || ahead >= target || i === ranges.length - 1) break;
        } else if (warming && start > video.currentTime && stop - start >= target) {
          // An actual discontinuity needs one seek to a playable range.
          video.currentTime = start;
          ahead = stop - start;
          break;
        }
      }
      if (!warming && !video.paused && !video.seeking && ahead < 0.3) {
        warming = true;
        target = Math.min(8, target + 1);
        video.pause();
      }
      if (warming && !playingRequest && ahead >= target) {
        playingRequest = true;
        void video.play().then(() => {
          warming = false;
          started = true;
        }).catch((error: Error) => {
          if (error.name !== "AbortError") fail();
        }).finally(() => { playingRequest = false; });
      }
      if (!warming && !video.paused) {
        const rate = Math.round(100 * clamp(mediaRate + (ahead - target) * 0.035, 0.8, 1.15)) / 100;
        if (Math.abs(rate - video.playbackRate) >= 0.019) video.playbackRate = rate;
      }
      report(ahead, warming);
    }
    if (now - lastData > 25000 || (!started && now - opened > 35000) || video.error) fail();
  }, 350);
  return () => window.clearInterval(tick);
}
