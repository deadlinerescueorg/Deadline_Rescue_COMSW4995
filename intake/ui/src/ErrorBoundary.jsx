/**
 * Error boundary that keeps one crashing panel from blanking the whole page.
 *
 * React unmounts the entire tree when a render throws and nothing catches it.
 * Wrapping each major panel (intake, schedule, assistant) and the app itself
 * means a bad server reply in one panel leaves the others usable, and the
 * student sees a plain explanation with a way to recover instead of a white
 * screen.
 */
import { Component } from "react";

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
        <h2>Something went wrong in {this.props.name}</h2>
        <p>
          The rest of the page still works and your saved work is safe on the
          server. Reload the page to try this part again.
        </p>
        <div className="row">
          <button type="button" onClick={() => window.location.reload()}>
            Reload page
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => this.setState({ failed: false })}
          >
            Try again without reloading
          </button>
        </div>
      </section>
    );
  }
}
