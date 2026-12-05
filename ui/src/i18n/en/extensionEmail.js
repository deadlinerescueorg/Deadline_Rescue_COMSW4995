/** English text for the "ask for more time" email dialog and its draft. */
export default {
  "extensionEmail.open": "Draft an email asking for more time",
  "extensionEmail.title": "Ask for more time",
  "extensionEmail.sendNote": "You review and send it yourself.",
  "extensionEmail.neverSends": "Deadline Rescue never sends email.",
  "extensionEmail.writing": "Writing your draft…",
  "extensionEmail.nothingHint":
    "Good news for this one. If a different assignment is tight, close this and pick that one instead.",
  "extensionEmail.tryAgain": "Try again",
  "extensionEmail.failed": "Couldn’t write the draft. Please try again.",
  "extensionEmail.sourceAssistant":
    "Written by your assistant from the facts in your plan.",
  "extensionEmail.sourceTemplate":
    "A ready-made draft, filled in from the facts in your plan.",
  "extensionEmail.fillIn":
    "Fill in the [bracketed] names, and change anything you like.",
  // Not "Email language": a label containing "Email" would also match the
  // email box's own label for assistive tech and tests that look it up.
  "extensionEmail.language": "Write it in",
  "extensionEmail.subject": "Subject",
  "extensionEmail.email": "Email",
  "extensionEmail.copy": "Copy",
  "extensionEmail.openMail": "Open in email app",
  "extensionEmail.copied": "Copied. Paste it into your email.",
  "extensionEmail.copyFailed":
    "Couldn’t copy automatically. Select the text and copy it yourself.",
  // What lands on the clipboard: the subject line, a blank line, the body.
  "extensionEmail.copyText": "Subject: {subject}\n\n{body}",

  // Why the standard wording was used, in the student’s terms.
  "extensionEmail.reason.no_key":
    "Add your own key in Settings and the assistant can phrase it more personally.",
  "extensionEmail.reason.flagged":
    "The assignment’s name looked unusual, so this uses the standard wording.",
  "extensionEmail.reason.busy":
    "The assistant is busy, so this uses the standard wording.",
  "extensionEmail.reason.model_error":
    "The assistant couldn’t answer just now, so this uses the standard wording.",
  "extensionEmail.reason.timeout":
    "The assistant took too long, so this uses the standard wording. You can try again in a moment.",
  "extensionEmail.reason.rate_limited":
    "Your model provider asked for a short pause, so this uses the standard wording. Try again in a minute.",
  "extensionEmail.reason.key_rejected":
    "Your provider didn’t accept the saved key, so this uses the standard wording. You can check it in Settings.",
  "extensionEmail.reason.unavailable":
    "Your model provider isn’t available right now, so this uses the standard wording.",
  "extensionEmail.reason.provider_rejected":
    "Your model provider couldn’t take this request, so this uses the standard wording.",
  "extensionEmail.reason.token_limit":
    "The assistant’s answer was cut off, so this uses the standard wording.",
  "extensionEmail.reason.rejected":
    "The assistant’s wording didn’t match your plan, so this uses the standard wording.",
  "extensionEmail.reason.no_date":
    "No later date in these two weeks gives this enough time, so it asks for a little more time without naming one.",
};
