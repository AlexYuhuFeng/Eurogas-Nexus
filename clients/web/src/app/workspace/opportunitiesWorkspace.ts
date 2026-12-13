/**
 * The Opportunities screen's panels, declared for the customisable workspace
 * (`panelLayout.ts`). The ids are the `data-opp-panel` values the browser acceptance harness
 * reads; they are never renamed or reused. Each panel's `cols` / `rows` are `[min, max, built-in]`
 * spans on the 12-column grid, one row being about 112 px: the limits keep a panel usable (a
 * price board needs four columns, a list two). The server holds the same registry and the same
 * limits (`screen_layouts.py`); `tests/contract/test_screen_layouts_registry.py` keeps them equal,
 * so keep each declaration on one line.
 *
 * The built-in arrangement is the screen's fixed layout as it was before panels could be moved:
 * the 1920 board by default, the narrower desktop's own order (no chart or fundamentals) as the
 * `desk` variant. News is a panel nobody sees until they add it.
 */
import type { ScreenSpec } from "./panelLayout.ts";

export const OPPORTUNITIES_SCREEN_ID = "opportunities";

export const OPPORTUNITIES_SPEC: ScreenSpec = {
  id: OPPORTUNITIES_SCREEN_ID,
  columns: 12,
  panels: [
    { id: "prices", cols: [6, 12, 7], rows: [3, 8, 4] },
    { id: "opportunities", cols: [3, 12, 5], rows: [2, 8, 4] },
    { id: "spreads", cols: [3, 12, 4], rows: [2, 8, 4] },
    { id: "chart", cols: [3, 12, 3], rows: [2, 8, 4] },
    { id: "fundamentals", cols: [2, 12, 3], rows: [2, 8, 4] },
    { id: "due", cols: [2, 6, 2], rows: [1, 6, 2] },
    { id: "deadlines", cols: [2, 6, 2], rows: [1, 6, 2] },
    { id: "news", cols: [2, 12, 3], rows: [2, 8, 4], hiddenByDefault: true },
  ],
  variants: {
    // 1200-1799 px: prices and spreads on top, the list and the side column under them.
    desk: {
      order: ["prices", "spreads", "opportunities", "due", "deadlines", "chart", "fundamentals", "news"],
      hidden: ["chart", "fundamentals", "news"],
      sizes: { prices: [7, 4], spreads: [5, 4], opportunities: [9, 4], due: [3, 2], deadlines: [3, 2] },
    },
  },
};

/** The built-in layout a window width gets: the wide board from 1800 px, the desk's under it. */
export function opportunitiesVariant(layout: string): "desk" | null {
  return layout === "desk" ? "desk" : null;
}

/** The i18n key of a panel's name (the arrange controls name each panel by it). */
export const OPPORTUNITIES_PANEL_TITLES: Readonly<Record<string, string>> = {
  prices: "board.prices_title",
  opportunities: "opp.list.title",
  spreads: "board.spreads_title",
  chart: "opp.chart.title",
  fundamentals: "board.fund.title_panel",
  due: "opp.due.title",
  deadlines: "opp.deadlines.title",
  news: "opp.news.title",
};
