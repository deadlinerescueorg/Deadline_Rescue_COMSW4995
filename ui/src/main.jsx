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
import InstallHint from "./InstallHint.jsx";
import OfflineBanner from "./OfflineBanner.jsx";
import { registerServiceWorker } from "./serviceWorker.js";

// Offline support exists in production builds only.
registerServiceWorker();

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <OfflineBanner />
    <InstallHint />
    <ErrorBoundary name="Deadline Rescue">
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
