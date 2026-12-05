/**
 * React glue for the focus timer: the stored timer as state, kept in step
 * with other tabs, and the optional soft chime at the planned end.
 *
 * The timer itself is plain data (see focusTimer.js); this hook only reads
 * and writes its localStorage slot, so a reload or another tab sees the same
 * timer. The chime is scheduled with one `setTimeout` computed from the
 * stored timestamps, and recomputed whenever the timer changes, so it never
 * depends on an interval keeping time.
 */
import { useCallback, useEffect, useState } from "react";
import {
  clearTimer,
  elapsedMs,
  FOCUS_KEY,
  isPaused,
  loadTimer,
  plannedMs,
  saveTimer,
} from "./focusTimer.js";

/**
 * A chime more than this late (the page was closed when the planned time
 * ran out) would only startle; it is skipped and marked as played.
 */
const LATE_CHIME_MS = 60_000;

let audio = null;

/**
 * Create or wake the audio context. Browsers only allow sound after a user
 * gesture, so call this from a click (turning the chime on, starting a
 * session). Returns the context, or null where audio is unavailable.
 *
 * @returns {AudioContext|null}
 */
export function primeChime() {
  const Context = globalThis.AudioContext ?? globalThis.webkitAudioContext;
  if (!Context) return null;
  try {
    audio ??= new Context();
    if (audio.state === "suspended") audio.resume().catch(() => {});
    return audio;
  } catch {
    return null;
  }
}

/**
 * Two soft sine notes a fifth apart, fading in and out over about two
 * seconds: noticeable, never alarming. Does nothing where audio is
 * unavailable or blocked.
 */
export function playChime() {
  const context = primeChime();
  if (!context) return;
  try {
    const start = context.currentTime;
    for (const [frequency, offset] of [
      [523.25, 0],
      [783.99, 0.4],
    ]) {
      const tone = context.createOscillator();
      const volume = context.createGain();
      tone.type = "sine";
      tone.frequency.value = frequency;
      volume.gain.setValueAtTime(0.0001, start + offset);
      volume.gain.exponentialRampToValueAtTime(0.12, start + offset + 0.08);
      volume.gain.exponentialRampToValueAtTime(0.0001, start + offset + 1.6);
      tone.connect(volume).connect(context.destination);
      tone.start(start + offset);
      tone.stop(start + offset + 1.7);
    }
  } catch {
    // A failed chime must never disturb the session.
  }
}

/**
 * The stored focus timer as React state.
 *
 * @returns {[import("./focusTimer.js").FocusTimer|null, (next: object|null) => void]}
 *   The timer and a setter that also saves it (or clears it for null).
 */
export function useStoredTimer() {
  const [timer, setState] = useState(loadTimer);
  useEffect(() => {
    // Another tab started, paused or finished a timer: show the same one.
    function sync(event) {
      if (event.key === FOCUS_KEY || event.key === null) setState(loadTimer());
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  const setTimer = useCallback((next) => {
    if (next) saveTimer(next);
    else clearTimer();
    setState(next);
  }, []);
  return [timer, setTimer];
}

/**
 * Play the chime once when a running timer reaches its planned length.
 *
 * With the chime off nothing plays, but the moment is still marked, so
 * turning the chime on later does not ring for a time already passed. When
 * several tabs show the same timer, the first to mark it rings; the others
 * see the stored mark and stay quiet.
 *
 * @param {import("./focusTimer.js").FocusTimer|null} timer
 * @param {boolean} enabled The student's chime preference.
 * @param {(next: object) => void} setTimer Saves the timer.
 */
export function useChime(timer, enabled, setTimer) {
  useEffect(() => {
    if (!timer || timer.finishedAt !== null || timer.chimed || isPaused(timer))
      return undefined;
    const ring = (late) => {
      // Another tab with the same timer may have rung a moment ago.
      const stored = loadTimer();
      const rung = stored?.startedAt === timer.startedAt && stored.chimed;
      if (enabled && !rung && late < LATE_CHIME_MS) playChime();
      setTimer({ ...timer, chimed: true });
    };
    const left = plannedMs(timer) - elapsedMs(timer, Date.now());
    if (left <= 0) {
      ring(-left);
      return undefined;
    }
    const id = setTimeout(() => ring(0), left);
    return () => clearTimeout(id);
  }, [timer, enabled, setTimer]);
}
