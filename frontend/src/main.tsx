import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "@/app/App";
import "@/index.css";
import "@/shared/ui/focus.css";
import { installFocusModality } from "@/shared/ui/focusModality";
import { installAndroidDownloadTransport } from "@/shared/lib/workspaceDownload";
import { installWorkspaceReports } from "@/shared/lib/workspaceReport";

installFocusModality();
installAndroidDownloadTransport();
installWorkspaceReports();

const rootElement = document.getElementById("root");

if (!rootElement) {
  throw new Error("Root element not found");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
