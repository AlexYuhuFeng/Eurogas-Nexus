/**
 * The desk's freshness (FRESH-02), from the one `GET /api/desk/today` read: the line on a
 * simulated desk's context strip and on Position, and the named list of figures that are not
 * current, which the line's popover and the top bar's status panel both draw, so both say the
 * same thing. Choosing a figure opens the page that is its home (`staleFigureHome`).
 */
import type { DeskTodayDTO } from "@/api/client";
import { staleFigureHome } from "@/app/model/staleFigureHome";
import { stateWords } from "@/app/model/todayModel";
import { useCompactWidth } from "@/app/shell/useShellLayout";
import { Popover } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Open a figure's home page (`staleFigureHome`), with the view it names. */
export function openFigureHome(openWorkspace: (page: "market" | "contracts" | "research", task?: string) => void, key: string): void {
  const home = staleFigureHome(key);
  openWorkspace(home.page, home.task);
  if (!home.params) return;
  const url = new URL(window.location.href);
  for (const [name, value] of Object.entries(home.params)) url.searchParams.set(name, value);
  window.history.replaceState(window.history.state, "", url);
  window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
}

/** The named list of figures that are not current, each leading to its home page. */
export function StaleFigureList({
  figures,
  t,
  nowMs,
  onChoose,
}: {
  figures: DeskTodayDTO["stale_figures"];
  t: Translate;
  nowMs: number;
  onChoose: (key: string) => void;
}) {
  return (
    <ul className="today-stale-list" data-stale-figures={figures.length}>
      {figures.map((figure) => (
        <li key={figure.key}>
          <button type="button" className="today-stale-item" onClick={() => onChoose(figure.key)}>
            <span>{figure.label}</span>
            <span className="today-stale-state" data-state={figure.state}>
              {stateWords({ ...figure, simulated: false }, nowMs, t) ?? figure.state}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * The freshness line. Late or stale figures are named in a popover, each leading to its home
 * page; a simulated desk's static store is not counted as stale.
 */
export function FigureFreshness({
  today,
  t,
  nowMs,
  onOpenFigure,
}: {
  today: DeskTodayDTO | null;
  t: Translate;
  nowMs: number;
  /** Open the page where a figure is shown; without it the list only names the figures. */
  onOpenFigure?: (key: string) => void;
}) {
  const compact = useCompactWidth();
  if (!today) return null;
  const stale = today.stale_figures;
  return (
    // Each simulated figure carries its own source mark (or the page's one source line when every
    // figure is simulated); the freshness line adds no label of its own.
    <span className="today-freshness" data-today-freshness={today.simulated ? "simulated" : stale.length ? "stale" : "current"}>
      {stale.length > 0 && (
        <Popover
          label={t("today.stale_title")}
          id="stale-figures"
          width="sm"
          placement="bottom-end"
          trigger={(props) => (
            <button {...props} type="button" className={`today-stale-trigger${today.simulated ? "" : " is-degraded"}`}>
              {t(compact ? "today.stale_link_short" : "today.stale_link", { count: stale.length })}
            </button>
          )}
        >
          {(close) => (
            <>
              <h3>{t("today.stale_title")}</h3>
              <StaleFigureList
                figures={stale}
                t={t}
                nowMs={nowMs}
                onChoose={(key) => {
                  close();
                  onOpenFigure?.(key);
                }}
              />
            </>
          )}
        </Popover>
      )}
      {!today.simulated && stale.length === 0 && <span className="today-fresh">{t("today.all_current")}</span>}
    </span>
  );
}
