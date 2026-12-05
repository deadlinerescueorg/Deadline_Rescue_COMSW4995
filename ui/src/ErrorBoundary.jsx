/**
 * Error boundary that keeps one crashing panel from blanking the whole page.
 *
 * React unmounts the entire tree when a render throws and nothing catches it.
 * Wrapping each major panel (intake, schedule, assistant) and the app itself
 * means a bad server reply in one panel leaves the others usable, and the
 * student sees a plain explanation with a way to recover instead of a white
 * screen. The text is read at render time, so it follows the language
 * whenever the parent re-renders.
 */
import { Component } from "react";
import { t } from "./i18n/index.js";

/**
 * Catch render errors in `children` and show a friendly fallback.
 *
 * @extends {Component<{name: string, children?: import("react").ReactNode}, {failed: boolean}>}
 */
export default class ErrorBoundary extends Component {
  state = { failed: false };

  /** Switch to the fallback after a descendant throws while rendering. */
  static getDerivedStateFromError() {
    return { failed: true };
  }

  /** Keep the details in the console for whoever debugs the report. */
  componentDidCatch(error, info) {
    console.error(`${this.props.name} crashed`, error, info?.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <section className="crash" role="alert">
        <h2>{t("errorBoundary.title", { name: this.props.name })}</h2>
        <p>{t("errorBoundary.body")}</p>
        <div className="row">
          <button type="button" onClick={() => window.location.reload()}>
            {t("errorBoundary.reload")}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => this.setState({ failed: false })}
          >
            {t("errorBoundary.retry")}
          </button>
        </div>
      </section>
    );
  }
}
