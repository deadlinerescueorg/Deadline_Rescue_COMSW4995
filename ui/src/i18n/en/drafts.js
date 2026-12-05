/** English text for the assignment review helpers (`drafts.js`). */
export default {
  "drafts.merged": {
    one: "{count} assignment {found}.",
    other: "{count} assignments {found}.",
  },
  "drafts.duplicates": {
    one: "{count} already in your review list was skipped.",
    other: "{count} already in your review list were skipped.",
  },
  "drafts.overflow": {
    one: "Review holds at most {max} assignments at a time, so {count} was not added. Save these first, then add the rest.",
    other:
      "Review holds at most {max} assignments at a time, so {count} were not added. Save these first, then add the rest.",
  },
  "drafts.fallback":
    "The assistant couldn't read this, so the built-in reader was used.",
  "drafts.fallback.rate_limited": "The assistant is busy right now.",
  "drafts.fallback.key_rejected": "Check your key in Settings → Assistant.",
  "drafts.fallback.settings": "Check your key in Settings → Assistant.",
  "drafts.flags":
    "Parts of this document read like instructions; they were treated as text only.",
};
