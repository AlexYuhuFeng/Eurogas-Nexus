import { useSyncExternalStore } from "react";

import { readPnlColorConvention, type PnlColorConvention } from "./pnlColor.ts";

/**
 * The P&L colour convention, for code that paints with literal colours (the map's canvas) and so
 * cannot follow `data-pnl` through CSS. It updates when the convention changes on the document.
 */
function subscribe(onChange: () => void): () => void {
  if (typeof MutationObserver === "undefined" || typeof document === "undefined") return () => undefined;
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-pnl"] });
  return () => observer.disconnect();
}

export function usePnlColorConvention(): PnlColorConvention {
  return useSyncExternalStore(subscribe, () => readPnlColorConvention(), () => "green_up");
}
