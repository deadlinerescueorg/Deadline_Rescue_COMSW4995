/**
 * A calm banner for when the plan on screen is the saved copy.
 *
 * Offline: "You're offline — here's your plan as of 9:40 AM. Changes will need
 * a connection." After the connection returns while the stored copy is still
 * showing, it offers one action: refresh. It is a polite status, not an
 * alert, because nothing is wrong; the plan is still right there.
 */
import { useI18n } from "./i18n/index.js";
import { offlineMessage, useOffline } from "./offline.js";
import "./offline.css";

export default function OfflineBanner() {
  // Subscribing keeps the sentence (and its clock) in the chosen language.
  const { t } = useI18n();
  const current = useOffline();
  const message = offlineMessage(current);
  if (!message) return null;
  return (
    <div className="offline-banner" role="status">
      <span>{message}</span>
      {current.stale && (
        <button
          type="button"
          className="secondary"
          onClick={() => globalThis.location.reload()}
        >
          {t("common.refresh")}
        </button>
      )}
    </div>
  );
}
