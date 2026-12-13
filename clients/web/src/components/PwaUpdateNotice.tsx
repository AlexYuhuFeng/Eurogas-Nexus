import { useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import {
  applyServiceWorkerUpdate,
  subscribeServiceWorkerUpdate,
  updateAvailable,
} from "@/app/pwa/serviceWorker";
import "./PwaWorkstation.css";

/**
 * A quiet, non-blocking notice that a new version is installed. It never reloads by itself: the
 * trader picks the moment (a reload drops the open screen), and the notice can simply be ignored.
 */
export function PwaUpdateNotice() {
  const { t } = useTranslation();
  const available = useSyncExternalStore(subscribeServiceWorkerUpdate, updateAvailable, () => false);
  if (!available) return null;
  return (
    <div className="pwa-update-notice" role="status" aria-live="polite" data-pwa-update>
      <span>{t("pwa.update_available")}</span>
      <button type="button" onClick={applyServiceWorkerUpdate}>
        {t("pwa.update_reload")}
      </button>
    </div>
  );
}
