/**
 * Settings → Language: English, Español, or "Match my browser" (the default).
 *
 * A native radio group, like Appearance, so it is labelled and keyboard
 * operable for free. A choice applies at once, is remembered on this device
 * (see i18n/language.js) and is sent to the server as `X-Chat-Language` on
 * every request, so the plan's notes and the assistant answer in it too.
 * Language names stay in their own language so someone who cannot read the
 * current one can still find theirs.
 */
import { useId, useSyncExternalStore } from "react";
import { useI18n } from "./i18n/index.js";
import {
  LANGUAGE_PREFERENCES,
  readLanguagePreference,
  saveLanguagePreference,
  subscribeLanguage,
} from "./i18n/language.js";

export default function LanguageSettings() {
  const { t } = useI18n();
  const titleId = useId();
  const name = useId();
  const preference = useSyncExternalStore(
    subscribeLanguage,
    readLanguagePreference,
    () => "auto",
  );

  return (
    <section aria-labelledby={titleId} className="panel language">
      <h2 id={titleId}>{t("settings.language.title")}</h2>
      <fieldset>
        <legend>{t("settings.language.legend")}</legend>
        <div className="segmented">
          {LANGUAGE_PREFERENCES.map((choice) => (
            <label key={choice}>
              <input
                type="radio"
                name={name}
                value={choice}
                checked={preference === choice}
                onChange={() => saveLanguagePreference(choice)}
              />
              {/* Language names are shown in their own language, so a screen
                  reader pronounces each one correctly. */}
              <span lang={choice === "auto" ? undefined : choice}>
                {t(`settings.language.${choice}`)}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <p className="hint">{t("settings.language.note")}</p>
    </section>
  );
}
