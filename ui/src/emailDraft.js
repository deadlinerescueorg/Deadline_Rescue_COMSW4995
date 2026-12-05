/** Shared constants and helpers for the "ask for more time" email dialog. */

export const EXTENSION_DRAFT = "/api/agent/extension-draft";
export const SEND_NOTE = "You review and send it yourself.";
export const COPIED = "Copied. Paste it into your email.";
export const COPY_FAILED =
  "Couldn’t copy automatically. Select the text and copy it yourself.";

/** Why the standard wording was used, in the student’s terms. */
export const REASONS = {
  no_key:
    "Add your own key in Settings and the assistant can phrase it more personally.",
  flagged:
    "The assignment’s name looked unusual, so this uses the standard wording.",
  busy: "The assistant is busy, so this uses the standard wording.",
  model_error:
    "The assistant couldn’t answer just now, so this uses the standard wording.",
  timeout:
    "The assistant took too long, so this uses the standard wording. You can try again in a moment.",
  rate_limited:
    "Your model provider asked for a short pause, so this uses the standard wording. Try again in a minute.",
  key_rejected:
    "Your provider didn’t accept the saved key, so this uses the standard wording. You can check it in Settings.",
  unavailable:
    "Your model provider isn’t available right now, so this uses the standard wording.",
  provider_rejected:
    "Your model provider couldn’t take this request, so this uses the standard wording.",
  token_limit:
    "The assistant’s answer was cut off, so this uses the standard wording.",
  rejected:
    "The assistant’s wording didn’t match your plan, so this uses the standard wording.",
  no_date:
    "No later date in these two weeks gives this enough time, so it asks for a little more time without naming one.",
};

/** A `mailto:` link that opens the student’s own email app with the draft. */
export function mailtoHref(subject, body) {
  const crlf = body.replace(/\r?\n/g, "\r\n");
  return `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(crlf)}`;
}
