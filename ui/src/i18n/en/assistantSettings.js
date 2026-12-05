/** English text for Settings → Assistant (the student's own model key). */
export default {
  "assistantSettings.title": "Assistant",
  "assistantSettings.intro":
    "The assistant needs your own key from Gemini or OpenRouter. Everything else works without one.",
  "assistantSettings.provider": "Provider",
  "assistantSettings.getKey": "Get a {provider} key",
  "assistantSettings.key": "Key",
  "assistantSettings.hide": "Hide",
  "assistantSettings.show": "Show",
  "assistantSettings.model": "Model",
  "assistantSettings.remember": "Remember on this device",
  "assistantSettings.rememberHint":
    "Off by default: the key is cleared when the tab closes. Remembering keeps it in this browser’s storage, so don’t use it on a shared computer.",
  "assistantSettings.test": "Test key",
  "assistantSettings.forget": "Forget key",
  "assistantSettings.privacy":
    "Your key stays in this browser and is sent only with your own chat requests; the server never stores it. Google’s unpaid tier may use prompts to improve its products, so don’t paste sensitive personal data.",
  "assistantSettings.savedDevice":
    "Saved. It stays on this device until you forget it.",
  "assistantSettings.savedTab":
    "Saved for this tab. It clears when you close the tab.",
  "assistantSettings.testing": "Testing your key…",
  "assistantSettings.testFailed": "The key could not be tested. Try again.",
  "assistantSettings.removed": "Your key was removed from this browser.",

  // Plain-language results for each test outcome the server can report.
  "assistantSettings.result.ok": "That key works.",
  "assistantSettings.result.rejected":
    "That key was rejected. Check it and try again.",
  "assistantSettings.result.rate_limited":
    "That key hit its rate limit. Try again in a minute.",
  "assistantSettings.result.unavailable":
    "The provider could not be reached. Try again soon.",
};
