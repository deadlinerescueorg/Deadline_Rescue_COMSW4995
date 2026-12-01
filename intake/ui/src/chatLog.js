/**
 * Helpers for the assistant's action log.
 */

/**
 * Collapse identical consecutive log entries into one with a count.
 *
 * @param {object[]} actions
 * @returns {{entry: object, count: number}[]}
 */
export function groupActions(actions) {
  const groups = [];
  for (const entry of actions) {
    const last = groups.at(-1);
    if (
      last &&
      last.entry.kind === entry.kind &&
      last.entry.name === entry.name &&
      last.entry.status === entry.status &&
      last.entry.summary === entry.summary
    ) {
      last.count += 1;
    } else {
      groups.push({ entry, count: 1 });
    }
  }
  return groups;
}
