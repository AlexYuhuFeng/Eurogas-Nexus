// The design system loads first: it declares the cascade-layer order every stylesheet uses.
import "./styles/design-system.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./i18n";
import { applyStoredDensity, applyStoredPnlColors } from "@/app/preferences/remotePreferences";
import { applyStoredReadingSize } from "@/stores/readingSize";
import App from "./App";
import { PwaUpdateNotice } from "@/components/PwaUpdateNotice";
import { registerServiceWorker } from "@/app/pwa/serviceWorker";

applyStoredPnlColors();
applyStoredDensity();
applyStoredReadingSize();
registerServiceWorker();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
    <PwaUpdateNotice />
  </StrictMode>
);
