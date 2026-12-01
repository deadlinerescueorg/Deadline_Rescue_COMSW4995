/** Entry point: mount the Deadline Rescue app into #root. */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
// Self-hosted fonts (OFL): Newsreader for the headline, Lexend (designed to
// reduce visual stress while reading) for everything else. No request leaves
// for a font CDN.
import "@fontsource-variable/newsreader/opsz.css";
import "@fontsource-variable/lexend";
import "./style.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <ErrorBoundary name="Deadline Rescue">
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
