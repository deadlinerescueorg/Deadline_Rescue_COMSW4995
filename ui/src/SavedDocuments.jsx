/**
 * Settings → Saved documents: the files whose full text the assistant can
 * quote, with a way to delete each one.
 *
 * Talks to `/api/intake/documents`: `GET` lists `{id, name, course, pages,
 * characters}` (never the text) and `DELETE /{id}` removes one document's
 * text. Deleting keeps every assignment and its short excerpt. The panel
 * hides itself when the server has no such route (404/405).
 */
import { useEffect, useId, useState } from "react";
import {
  BASE,
  CSRF_HEADERS,
  isMissingRoute,
  requestJson,
  requestNoContent,
} from "./api.js";
import { t, useI18n } from "./i18n/index.js";

const DOCUMENTS = `${BASE}/documents`;

/** "3 pages" / "1 page", with the course when known. */
function detail(doc) {
  const pages = Number.isInteger(doc.pages) ? doc.pages : 1;
  const parts = [t("savedDocuments.pages", { count: pages })];
  if (typeof doc.course === "string" && doc.course) parts.unshift(doc.course);
  return parts.join(" · ");
}

/** Keep only well-formed entries so one bad row cannot crash Settings. */
function documentList(items) {
  return (Array.isArray(items) ? items : []).filter(
    (d) => d && typeof d.id === "string" && typeof d.name === "string",
  );
}

/**
 * @param {object} props
 * @param {boolean} [props.disabled] Lock deletion while the page is busy.
 */
export default function SavedDocuments({ disabled = false }) {
  // Subscribes to language changes; `detail` above calls the module-level `t`.
  useI18n();
  const titleId = useId();
  const [state, setState] = useState("loading"); // loading | ready | hidden | failed
  const [documents, setDocuments] = useState([]);
  const [working, setWorking] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    requestJson(DOCUMENTS)
      .then((data) => {
        if (!live) return;
        setDocuments(documentList(data));
        setState("ready");
      })
      .catch((e) => {
        if (!live) return;
        if (isMissingRoute(e)) setState("hidden");
        else {
          setState("failed");
          setError(e.message);
        }
      });
    return () => {
      live = false;
    };
  }, []);

  async function remove(doc) {
    const ok = window.confirm(t("savedDocuments.confirm", { name: doc.name }));
    if (!ok) return;
    setWorking(true);
    setError("");
    setStatus(t("savedDocuments.working"));
    try {
      await requestNoContent(`${DOCUMENTS}/${encodeURIComponent(doc.id)}`, {
        method: "DELETE",
        headers: CSRF_HEADERS,
      });
      setDocuments((current) => current.filter((d) => d.id !== doc.id));
      setStatus(t("savedDocuments.deleted", { name: doc.name }));
    } catch (e) {
      if (e?.status === 404) {
        setDocuments((current) => current.filter((d) => d.id !== doc.id));
        setStatus(t("savedDocuments.alreadyDeleted", { name: doc.name }));
      } else {
        setStatus("");
        setError(e?.message || t("savedDocuments.failedGeneric"));
      }
    } finally {
      setWorking(false);
    }
  }

  if (state === "hidden") return null;
  return (
    <section aria-labelledby={titleId} className="panel saved-documents">
      <h2 id={titleId}>{t("savedDocuments.title")}</h2>
      <p className="hint">{t("savedDocuments.hint")}</p>
      {state === "loading" && (
        <p className="hint">{t("savedDocuments.checking")}</p>
      )}
      {state === "failed" && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {state === "ready" && documents.length === 0 && (
        <p className="hint">{t("savedDocuments.empty")}</p>
      )}
      {documents.length > 0 && (
        <ul className="saved-list">
          {documents.map((doc) => (
            <li key={doc.id} className="row">
              <span>
                <strong>{doc.name}</strong>
                <small> · {detail(doc)}</small>
              </span>
              <button
                type="button"
                className="link"
                disabled={disabled || working}
                aria-label={t("savedDocuments.deleteLabel", { name: doc.name })}
                onClick={() => remove(doc)}
              >
                {t("savedDocuments.delete")}
              </button>
            </li>
          ))}
        </ul>
      )}
      <p role="status">{status}</p>
      {error && state === "ready" && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </section>
  );
}
