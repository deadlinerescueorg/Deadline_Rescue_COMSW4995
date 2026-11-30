/**
 * Thin client for the workspace APIs.
 *
 * Calls return data or reject with an `Error` that the interface can display.
 */

export const BASE = "/api/intake";

const SERVER_ERROR =
  "The server could not complete the request. Please try again.";

/** Fetch an endpoint under the intake API. */
export function api(path, options) {
  return requestJson(BASE + path, options);
}

/**
 * Fetch an API endpoint and return its JSON body.
 *
 * @param {string} path Full API path.
 * @param {RequestInit} [options] Standard `fetch` options.
 * @returns {Promise<any>} Parsed JSON response.
 * @throws {Error} With a displayable message and `status` for HTTP failures.
 */
export async function requestJson(path, options) {
  const res = await checkedResponse(path, options);
  const body = await responseJson(res);
  if (body === null) throw Error(SERVER_ERROR);
  return body;
}

/** Fetch a calendar attachment using the same workspace session. */
export async function requestCalendar(path, options) {
  const res = await checkedResponse(path, options);
  const contentType = res.headers.get("Content-Type")?.split(";")[0];
  if (contentType?.trim().toLowerCase() !== "text/calendar") {
    throw Error("The server did not return a calendar file.");
  }
  return res.blob();
}

async function checkedResponse(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) {
    const message = failure(res.status, await responseJson(res));
    throw Object.assign(Error(message), { status: res.status });
  }
  return res;
}

function responseJson(res) {
  // Proxies and server crashes can answer with HTML or plain text, so a
  // body that is not JSON must not turn into a cryptic SyntaxError.
  return res.json().catch(() => null);
}

/** Choose a student-facing message for a failed response. */
function failure(status, body) {
  if (typeof body?.detail === "string") return body.detail;
  if (status === 413) return "The file is too large to upload.";
  if (status >= 500) return SERVER_ERROR;
  return "Check the required fields and try again.";
}

/**
 * Build `fetch` options for a JSON POST.
 *
 * @param {unknown} data Value to serialize as the request body.
 * @returns {RequestInit}
 */
export const json = (data) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

/** Save a downloaded calendar file through a temporary link. */
export function saveCalendar(calendar) {
  const url = URL.createObjectURL(calendar);
  const link = document.createElement("a");
  link.href = url;
  link.download = "deadline-rescue.ics";
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
