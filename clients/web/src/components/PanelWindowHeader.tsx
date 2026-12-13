import { pageUsesTradingContext, type WorkspacePageId } from "@/workspaceNavigation";
import { modeLocationFromSearch, panelContextFields } from "@/app/navigation/modeNavigation";
import { primaryWorkspaceForPage } from "@/app/navigation/productNavigation";
import { tradingContextSummary } from "@/components/TradingContextControls";
import { WindowChannelChip } from "@/components/WindowLinkControls";
import { ReadingSizeToggle } from "@/components/ReadingSizeControls";
import { LiveIndicator } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

interface PanelWindowHeaderProps {
  activeWorkspace: WorkspacePageId;
  /** The shared trader context, read-only here (the page keeps its own controls). */
  context: { gasDay: string; deliveryProduct: string; hubId: string | null };
  language: string;
  t: Translate;
  /** "Open full workspace": this window stops being a panel. */
  onOpenFullWorkspace: () => void;
}

/**
 * The one slim row of a panel window (`?window=panel`), in place of the top bar: the task's name,
 * the trader context as text (only what the page does not show itself), the live connection, the
 * link, the reading-size switch and "Open full workspace".
 * No navigation, no search, no account menu, no alerts. It holds no high-frequency store state:
 * the only live read is the connection indicator, which is its own leaf.
 */
export function PanelWindowHeader({
  activeWorkspace,
  context,
  language,
  t,
  onOpenFullWorkspace,
}: PanelWindowHeaderProps) {
  const location = modeLocationFromSearch(activeWorkspace, window.location.search);
  const title = t(location?.task.labelKey ?? primaryWorkspaceForPage(activeWorkspace).labelKey);
  // Only the context the page does not show itself (the task's `panelContext` declaration, in the
  // mode registry): nothing is printed twice, and `[data-context-*]` stays unique in the window.
  // A page outside the registry prints none.
  const fields =
    pageUsesTradingContext(activeWorkspace) && location ? panelContextFields(location.task.panelContext) : [];
  const summary = fields.length
    ? tradingContextSummary(context, t, language, {
        showGasDay: fields.includes("gasDay"),
        showProduct: fields.includes("product"),
        showHub: fields.includes("hub"),
      })
    : null;
  return (
    <header
      className="panel-window-header"
      data-panel-window-header
      data-shell-region="global-context"
      aria-label={t("window.panel_label")}
    >
      <span className="panel-window-title" title={title} data-panel-window-title>{title}</span>
      {summary ? (
        <span
          className="panel-window-context"
          title={summary}
          data-context-gas-day={fields.includes("gasDay") ? context.gasDay : undefined}
          data-context-product={fields.includes("product") ? context.deliveryProduct : undefined}
          data-context-hub={fields.includes("hub") ? (context.hubId ?? "") : undefined}
        >
          {summary}
        </span>
      ) : null}
      <span className="panel-window-actions">
        <LiveIndicator t={t} />
        <WindowChannelChip t={t} />
        <ReadingSizeToggle t={t} />
        <button
          type="button"
          className="window-link-button"
          title={t("window.open_full_title")}
          data-panel-open-full
          onClick={onOpenFullWorkspace}
        >
          {t("window.open_full")}
        </button>
      </span>
    </header>
  );
}
