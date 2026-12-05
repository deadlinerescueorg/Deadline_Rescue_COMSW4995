/**
 * Shared constants and helpers for the "ask for more time" email dialog.
 *
 * Text the interface builds (the reassurance note, the copied-to-clipboard
 * confirmation, the "Subject:" line on the clipboard) comes from the
 * `extensionEmail.*` catalog and is read when needed, so it follows the
 * language picker. The draft's own subject and body stay as the server sent
 * them.
 */
import { t } from "./i18n/index.js";

export const EXTENSION_DRAFT = "/api/agent/extension-draft";

/** Reassurance that the student reviews and sends the email themselves. */
export const sendNote = () => t("extensionEmail.sendNote");
/** Confirmation after Copy worked. */
export const copiedNote = () => t("extensionEmail.copied");
/** Explanation after Copy was blocked. */
export const copyFailedNote = () => t("extensionEmail.copyFailed");

/** Fallback reasons the extension-draft endpoint can return. */
const REASON_CODES = [
  "no_key",
  "flagged",
  "busy",
  "model_error",
  "timeout",
  "rate_limited",
  "key_rejected",
  "unavailable",
  "provider_rejected",
  "token_limit",
  "rejected",
  "no_date",
];

/**
 * Why the standard wording was used, in the student’s terms. Each entry is a
 * getter, so reading it gives the sentence in the current language.
 *
 * @type {Record<string, string>}
 */
export const REASONS = Object.defineProperties(
  {},
  Object.fromEntries(
    REASON_CODES.map((code) => [
      code,
      { enumerable: true, get: () => t(`extensionEmail.reason.${code}`) },
    ]),
  ),
);

/** The text that Copy puts on the clipboard: subject line, blank line, body. */
export function copyText(subject, body) {
  return t("extensionEmail.copyText", { subject, body });
}

/** A `mailto:` link that opens the student’s own email app with the draft. */
export function mailtoHref(subject, body) {
  const crlf = body.replace(/\r?\n/g, "\r\n");
  return `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(crlf)}`;
}
