/**
 * A gentle, dismissible "Add to home screen" hint, shown once on phones.
 *
 * Chromium browsers hand the page an install prompt (`beforeinstallprompt`);
 * iOS has no such event, so there the hint explains the Share sheet. Either
 * way "Not now" is remembered and the hint never returns.
 */
import { useEffect, useState } from "react";
import {
  hintKind,
  isDismissed,
  isIos,
  isStandalone,
  markDismissed,
} from "./installHint.js";
import useMediaQuery from "./useMediaQuery.js";
import "./offline.css";

export default function InstallHint() {
  const mobile = useMediaQuery("(max-width: 700px) and (pointer: coarse)");
  const [dismissed, setDismissed] = useState(() => isDismissed());
  const [prompt, setPrompt] = useState(null);

  useEffect(() => {
    const keep = (event) => {
      event.preventDefault();
      setPrompt(event);
    };
    const installed = () => {
      markDismissed();
      setDismissed(true);
    };
    globalThis.addEventListener("beforeinstallprompt", keep);
    globalThis.addEventListener("appinstalled", installed);
    return () => {
      globalThis.removeEventListener("beforeinstallprompt", keep);
      globalThis.removeEventListener("appinstalled", installed);
    };
  }, []);

  const kind = hintKind({
    mobile,
    standalone: isStandalone(),
    dismissed,
    canPrompt: prompt !== null,
    ios: isIos(),
  });
  if (!kind) return null;

  function close() {
    markDismissed();
    setDismissed(true);
  }

  async function install() {
    const event = prompt;
    close();
    setPrompt(null);
    await event?.prompt();
  }

  return (
    <aside className="install-hint" aria-label="Add to home screen">
      <p>
        {kind === "ios"
          ? "Keep your plan one tap away, even offline: tap Share, then “Add to Home Screen”."
          : "Keep your plan one tap away, even offline. Add Deadline Rescue to your home screen."}
      </p>
      <div className="actions">
        {kind === "prompt" && (
          <button type="button" onClick={install}>
            Add to home screen
          </button>
        )}
        <button type="button" className="secondary" onClick={close}>
          Not now
        </button>
      </div>
    </aside>
  );
}
