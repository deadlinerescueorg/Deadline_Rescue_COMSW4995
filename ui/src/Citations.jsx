/**
 * Quoted sources under an assistant answer.
 *
 * Each quote was checked by the server against the stored document text, so
 * what appears here is exactly what the document says. The blocks are
 * deliberately quiet: a soft left rule, a serif quote and a small source line,
 * so a student reading a policy at a stressful moment sees the words and where
 * they live, nothing louder. Quotes render as plain text, never Markdown.
 */
import { citationList } from "./citations.js";
import { useI18n } from "./i18n/index.js";

/** Describe where a quote lives: document, page, and course when known. */
function sourceLine(c, t) {
  const where = [c.source];
  if (Number.isInteger(c.page) && c.page > 0)
    where.push(t("citations.page", { page: c.page }));
  if (typeof c.course === "string" && c.course) where.push(c.course);
  return where.join(" · ");
}

/**
 * @param {object} props
 * @param {object[]} props.citations Validated `{quote, source, page, course}`.
 */
export default function Citations({ citations }) {
  const { t } = useI18n();
  const items = citationList(citations);
  if (items.length === 0) return null;
  return (
    <section className="citations" aria-label={t("citations.title")}>
      <p className="citations-title">{t("citations.title")}</p>
      {items.map((c, i) => (
        <figure className="citation" key={`${c.source}-${c.page}-${i}`}>
          <blockquote>{c.quote}</blockquote>
          <figcaption>{sourceLine(c, t)}</figcaption>
        </figure>
      ))}
    </section>
  );
}
