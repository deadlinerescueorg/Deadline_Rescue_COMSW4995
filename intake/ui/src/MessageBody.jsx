/**
 * Render an assistant reply as Markdown, safely.
 *
 * Model output is untrusted text. react-markdown builds React elements
 * directly (no `innerHTML`), raw HTML in the reply is dropped (`skipHtml`),
 * images are not rendered (so a reply cannot load a tracking pixel), and
 * links keep only http(s) and mailto targets, open in a new tab, and carry
 * `rel="noopener noreferrer"`. Tables, lists and emphasis from GitHub-style
 * Markdown are supported because the model uses them.
 */
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

const SAFE_LINK = /^(https?:|mailto:)/i;

/** Keep only web and mail links; anything else becomes plain text. */
function safeUrl(url) {
  return SAFE_LINK.test(String(url ?? "").trim()) ? url : "";
}

const COMPONENTS = {
  a({ href, children }) {
    if (!href) return <span>{children}</span>;
    return (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    );
  },
};

/**
 * @param {object} props
 * @param {string} props.text Markdown from the assistant.
 */
export default function MessageBody({ text }) {
  return (
    <div className="markdown">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        disallowedElements={["img"]}
        unwrapDisallowed
        urlTransform={safeUrl}
        components={COMPONENTS}
      >
        {text}
      </Markdown>
    </div>
  );
}
