/**
 * Thin client for the workspace APIs.
 *
 * Calls return data or reject with an `Error` that the interface can display.
 * Rejections carry the HTTP `status`, the raw server `detail`, and, for
 * FastAPI validation errors (422), `fields`: one `{loc, msg}` entry per
 * problem so a form can focus the field that needs attention.
 */

import { requestLanguage } from "./i18n/language.js";
import { noteResponse } from "./offline.js";

export const BASE = "/api/intake";

/** Request header that tells the server which language to write in. */
export const LANGUAGE_HEADER = "X-Chat-Language";

/**
 * Header sent on every write, as a CSRF guard. A cross-site form cannot set
 * custom headers, so the server can refuse writes that lack it.
 */
export const CSRF_HEADERS = Object.freeze({
  "X-Requested-With": "deadline-rescue",
});

// Methods that only read; every other method gets `CSRF_HEADERS`.
const SAFE_METHODS = new Set(["GET", "HEAD"]);

const SERVER_ERROR =
  "The server could not complete the request. Please try again.";

// Student-facing names for request fields that FastAPI reports in `loc`.
const FIELD_NAMES = {
  title: "Assignment",
  course: "Course",
  due: "Due date",
  minutes: "Time needed",
  priority: "Priority",
  source: "Source",
  page: "Page",
  excerpt: "Excerpt",
  timezone: "Time zone",
  text: "Assignment instructions",
  file: "File",
  start: "Start",
  end: "End",
  label: "Label",
  entry_id: "Work entry",
  daily_max_minutes: "Daily study limit",
  study_start: "Study hours start",
  study_end: "Study hours end",
  start_date: "First day",
  message: "Message",
};
// Collections whose items are numbered for the student ("task 2").
const ITEM_NAMES = { tasks: "task", blocked: "blocked period" };

/**
 * Request headers that carry the student's own model key to the agent.
 * They are the only place the key travels: never the URL or the form body.
 *
 * @param {{provider: string, model: string, key: string}} config
 * @returns {Record<string, string>}
 */
export function modelHeaders({ provider, model, key }) {
  return {
    "X-Model-Provider": provider,
    "X-Model-Name": model,
    "X-Model-Key": key,
  };
}

/**
 * Ask the server to try a key with one tiny request.
 *
 * @param {{provider: string, model: string, key: string}} config
 * @returns {Promise<{status: string, message: string}>}
 */
export function testModelKey(config) {
  return requestJson("/api/agent/key/test", {
    method: "POST",
    headers: modelHeaders(config),
  });
}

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

/**
 * Like `requestJson`, but also return the response headers, for endpoints
 * that report how they did the work (e.g. which reader parsed a document).
 *
 * @param {string} path Full API path.
 * @param {RequestInit} [options] Standard `fetch` options.
 * @returns {Promise<{body: any, headers: Headers}>}
 * @throws {Error} Exactly like `requestJson`.
 */
export async function requestJsonWithHeaders(path, options) {
  const res = await checkedResponse(path, options);
  const body = await responseJson(res);
  if (body === null) throw Error(SERVER_ERROR);
  return { body, headers: res.headers };
}

/** `requestJsonWithHeaders` for a path under the intake API. */
export function apiWithHeaders(path, options) {
  return requestJsonWithHeaders(BASE + path, options);
}

/**
 * Send a request whose success has no body (204 No Content), e.g. DELETE.
 *
 * @param {string} path Full API path.
 * @param {RequestInit} [options] Standard `fetch` options.
 * @returns {Promise<void>}
 * @throws {Error} Like `requestJson` for HTTP failures.
 */
export async function requestNoContent(path, options) {
  await checkedResponse(path, options);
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

/**
 * Whether a failure means this server does not offer the route at all.
 *
 * FastAPI answers an unknown path with 404 `{"detail": "Not Found"}` and a
 * known path with the wrong method (or the static-file mount) with 405. A 404
 * with any other detail ("Assignment not found.") is a real answer from an
 * existing route, so it does not count.
 *
 * @param {unknown} error Rejection from one of the request helpers.
 * @returns {boolean}
 */
export function isMissingRoute(error) {
  const status = error?.status;
  return status === 405 || (status === 404 && error.detail === "Not Found");
}

/**
 * Add the headers every request carries: the student's language, so the
 * server writes its own text (plan notes, errors, chat) in it, and, on a
 * write, `CSRF_HEADERS`. The language header always reflects the current
 * choice, so a caller cannot send a stale one by accident.
 *
 * @param {RequestInit} [options] Standard `fetch` options.
 * @returns {RequestInit}
 */
function withRequestHeaders(options) {
  const method = (options?.method ?? "GET").toUpperCase();
  const headers =
    options?.headers instanceof Headers
      ? Object.fromEntries(options.headers)
      : options?.headers;
  return {
    ...options,
    headers: {
      ...headers,
      ...(SAFE_METHODS.has(method) ? {} : CSRF_HEADERS),
      [LANGUAGE_HEADER]: requestLanguage(),
    },
  };
}

async function checkedResponse(path, options) {
  const res = await fetch(path, withRequestHeaders(options));
  // A copy the service worker served from its cache puts the page in its
  // offline state (see offline.js).
  noteResponse(res);
  if (!res.ok) {
    const body = await responseJson(res);
    const message = failure(res.status, body, res.headers);
    throw Object.assign(Error(message), {
      status: res.status,
      detail: body?.detail,
      fields: validationErrors(body),
    });
  }
  return res;
}

function responseJson(res) {
  // Proxies and server crashes can answer with HTML or plain text, so a
  // body that is not JSON must not turn into a cryptic SyntaxError.
  return res.json().catch(() => null);
}

/** Return FastAPI's structured validation problems, or an empty list. */
function validationErrors(body) {
  if (!Array.isArray(body?.detail)) return [];
  return body.detail
    .filter((item) => item && Array.isArray(item.loc))
    .map((item) => ({ loc: item.loc, msg: String(item.msg ?? "") }));
}

/**
 * Describe where a validation problem is, e.g. "Deadline (task 2)".
 *
 * @param {Array<string|number>} loc FastAPI location, starting with "body".
 * @returns {string} Empty when the problem concerns the request as a whole.
 */
function fieldLabel(loc) {
  const path = loc[0] === "body" || loc[0] === "query" ? loc.slice(1) : loc;
  let field = "";
  const items = [];
  path.forEach((part, index) => {
    if (typeof part === "number") {
      const item = ITEM_NAMES[path[index - 1]] ?? "item";
      items.push(`${item} ${part + 1}`);
    } else if (!ITEM_NAMES[part]) {
      field = FIELD_NAMES[part] ?? part.replaceAll("_", " ");
    }
  });
  if (!field && items.length) {
    const [first, ...rest] = items;
    return [first[0].toUpperCase() + first.slice(1), ...rest].join(", ");
  }
  return items.length ? `${field} (${items.join(", ")})` : field;
}

/** Turn one validation problem into "Field (task 2): message". */
function describeProblem({ loc, msg }) {
  // Pydantic prefixes custom validator messages with "Value error, ".
  const text = msg.replace(/^Value error, /, "") || "Invalid value";
  const where = fieldLabel(loc);
  return where ? `${where}: ${text}` : text;
}

/** Choose a student-facing message for a failed response. */
function failure(status, body, headers) {
  if (typeof body?.detail === "string") return body.detail;
  const problems = validationErrors(body);
  if (status === 422 && problems.length) {
    const shown = problems.slice(0, 3).map(describeProblem);
    if (problems.length > shown.length)
      shown.push(`and ${problems.length - shown.length} more`);
    const text = shown.join("; ");
    return /[.!?]$/.test(text) ? text : `${text}.`;
  }
  if (status === 413) return "The file is too large to upload.";
  if (status === 429) {
    const wait = Number(headers?.get("Retry-After"));
    return wait > 0
      ? `Too many requests. Try again in ${wait} seconds.`
      : "Too many requests. Try again shortly.";
  }
  if (status >= 500) return SERVER_ERROR;
  return "Check the required fields and try again.";
}

/**
 * Build `fetch` options for a JSON request (POST unless `method` is given).
 *
 * @param {unknown} data Value to serialize as the request body.
 * @param {string} [method] HTTP method, e.g. "PUT".
 * @returns {RequestInit}
 */
export const json = (data, method = "POST") => ({
  method,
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
