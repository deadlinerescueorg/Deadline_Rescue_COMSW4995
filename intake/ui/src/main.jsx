/** Entry point: mount the Deadline Rescue app into #root. */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import "./style.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <ErrorBoundary name="Deadline Rescue">
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
