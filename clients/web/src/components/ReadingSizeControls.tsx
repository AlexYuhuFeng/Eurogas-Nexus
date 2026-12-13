import { useEffect } from "react";

import { useReadingSizeStore } from "@/stores/readingSize";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * Renders nothing: keeps this window's reading size in step with its kind. A panel window reads
 * Large and the full workspace Standard unless the user chose (app/model/readingSize.ts), so when
 * "Open full workspace" turns a panel into the full shell the default follows. It reads one
 * low-frequency store key of its own; the shell does not subscribe to it.
 */
export function ReadingSizeSync({ panel }: { panel: boolean }) {
  useEffect(() => {
    useReadingSizeStore.getState().followWindowKind(panel ? "panel" : "full");
  }, [panel]);
  return null;
}

/**
 * The quiet switch in the panel header: "Large text", pressed when this window reads Large. It
 * changes this window only; the same choice is in the command palette.
 */
export function ReadingSizeToggle({ t }: { t: Translate }) {
  const size = useReadingSizeStore((state) => state.size);
  const setSize = useReadingSizeStore((state) => state.setSize);
  return (
    <button
      type="button"
      className="window-link-button"
      title={t("window.reading_toggle_title")}
      aria-pressed={size === "large"}
      data-window-reading={size}
      onClick={() => setSize(size === "large" ? "standard" : "large")}
    >
      {t("window.reading_toggle")}
    </button>
  );
}
