/**
 * The Opportunities screen's News panel: the news items held, newest first, filed the way a gas
 * desk reads them. One segmented row of categories across the top (All, Outages, Supply, Demand,
 * Storage, Policy, Geopolitics, Market), each with the server's count, so the structure is
 * visible even where a category is empty; Outages has a second segmented choice (all, unplanned,
 * planned). A scope choice ("All news" | "My book") sits over any category, and when a hub is
 * chosen on the price board "this hub only" can follow it (off by default). Each line has its
 * category chip, title, source and time; an outage line adds its status and window, and its size
 * as the outage list states it. A click opens `NewsItemDetail` in a drawer. An empty category
 * says in one quiet line when a licensed service that would fill it is not connected (from the
 * source registry's own rows). The panel is hidden until a person adds it in arrange mode, and a
 * licensed headline service is never read (rule 18). Pure presentation of `GET /api/news`.
 */
import {
  chipKey,
  emptySlot,
  NEWS_TABS,
  OUTAGE_KINDS,
  outageKindCounts,
  tabCounts,
  type NewsChoice,
  type NewsLine,
  type NewsTab,
  type OutageKind,
} from "@/app/model/newsPanelModel";
import type { NewsSourceDTO } from "@/api/client";
import { Button, Instant, Segmented, Skeleton, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface NewsPanelProps {
  lines: readonly NewsLine[];
  loading: boolean;
  failed: boolean;
  t: Translate;
  onRetry: () => void;
  onOpen: (line: NewsLine) => void;
  choice: NewsChoice;
  onChoice: (choice: NewsChoice) => void;
  /** The server's count per category under every filter but the category; null before a read. */
  counts: Readonly<Record<string, number>> | null;
  sources: readonly NewsSourceDTO[];
  /** The hub chosen on the price board, if any (offers "this hub only"). */
  boardHub: string | null;
}

function Counted({ label, count }: { label: string; count: number | null }) {
  return (
    <>
      {label}
      {count === null ? null : <span className="opp-news-count">{count}</span>}
    </>
  );
}

export function NewsPanel({ lines, loading, failed, t, onRetry, onOpen, choice, onChoice, counts, sources, boardHub }: NewsPanelProps) {
  const shown = tabCounts(counts);
  const kinds = outageKindCounts(counts);
  const slot = emptySlot(choice.tab, counts, sources);
  return (
    <section className="nx-pnl opp-news" aria-labelledby="opp-news-title" data-opp-panel="news">
      <header className="nx-ph">
        <h2 id="opp-news-title">{t("opp.news.title")}</h2>
        <span className="nx-meta">{t("opp.news.meta")}</span>
      </header>
      <div className="opp-news-controls">
        <Segmented<NewsTab>
          label={t("opp.news.tabs_label")}
          className="opp-news-tabs"
          value={choice.tab}
          onChange={(tab) => onChoice({ ...choice, tab })}
          options={NEWS_TABS.map((tab) => ({
            value: tab,
            label: <Counted label={t(`opp.news.tab.${tab}`)} count={shown[tab]} />,
            dataAttributes: { "data-news-tab": tab, "data-news-count": shown[tab] === null ? undefined : String(shown[tab]) },
          }))}
        />
        {choice.tab === "outage" ? (
          <Segmented<OutageKind>
            label={t("opp.news.outage_label")}
            className="opp-news-kinds"
            value={choice.outage}
            onChange={(outage) => onChoice({ ...choice, outage })}
            options={OUTAGE_KINDS.map((kind) => ({
              value: kind,
              label: <Counted label={t(`opp.news.outage.${kind}`)} count={kinds[kind]} />,
              dataAttributes: { "data-news-outage": kind },
            }))}
          />
        ) : null}
        <div className="opp-news-scope">
          <Segmented<"all" | "mine">
            label={t("opp.news.scope_label")}
            value={choice.mine ? "mine" : "all"}
            onChange={(scope) => onChoice({ ...choice, mine: scope === "mine" })}
            options={[
              { value: "all", label: t("opp.news.scope.all"), dataAttributes: { "data-news-scope": "all" } },
              { value: "mine", label: t("opp.news.scope.mine"), dataAttributes: { "data-news-scope": "mine" } },
            ]}
          />
          {boardHub ? (
            <label className="opp-news-hub">
              <input type="checkbox" checked={choice.hubOnly} onChange={(event) => onChoice({ ...choice, hubOnly: event.target.checked })} data-news-hub-only="" />
              <span>{t("opp.news.hub_only", { hub: boardHub })}</span>
            </label>
          ) : null}
        </div>
      </div>
      {/* A scrolling list is reachable from the keyboard and named apart from its panel. */}
      <div className="nx-pb" tabIndex={0} role="region" aria-label={t("opp.news.list_label")}>
        {loading && lines.length === 0 ? (
          <Skeleton rows={4} label={t("board.loading")} />
        ) : failed && lines.length === 0 ? (
          <p className="nx-errline" role="alert">
            <span>{t("opp.news.error")}</span>
            <Button size="sm" variant="quiet" onClick={onRetry}>{t("opp.retry")}</Button>
          </p>
        ) : lines.length === 0 ? (
          <div data-news-empty="">
            <p className="nx-quiet">{choice.tab === "all" && !choice.mine ? t("opp.news.empty") : t("opp.news.empty_category", { category: t(`opp.news.tab.${choice.tab}`) })}</p>
            {slot ? <p className="nx-quiet" data-news-licensed="">{t("opp.news.licensed_slot", { publishers: slot.publishers })}</p> : null}
          </div>
        ) : (
          <ul className="opp-news-list" data-news-list={lines.length}>
            {lines.map((line) => (
              <li key={line.id} data-news-id={line.id} data-news-category={line.category} data-touches-book={line.touchesBook ? "true" : undefined}>
                <button type="button" className="opp-news-item" onClick={() => onOpen(line)} aria-label={t("opp.news.open", { title: line.title })}>
                  <span className="opp-news-title">{line.title}</span>
                  <span className="opp-news-meta">
                    <span className="opp-news-chip">{t(chipKey(line.category))}</span>
                    <span className="opp-news-source">{line.publisher}</span>
                    <span aria-hidden="true">·</span>
                    <Instant value={line.at} date="auto" fallback={t("news.time_unknown")} />
                    {line.touchesBook ? <StatusBadge tone="info" className="opp-news-book">{t("opp.news.touches")}</StatusBadge> : null}
                  </span>
                  {line.outage ? (
                    <span className="opp-news-outage" data-outage-status={line.outage.status}>
                      <span className="opp-news-status">{t(`opp.news.status.${line.outage.status}`)}</span>
                      <span aria-hidden="true">·</span>
                      <Instant value={line.outage.start} date="always" fallback="–" />
                      <span aria-hidden="true">–</span>
                      <Instant value={line.outage.end} date="always" fallback={t("opp.news.open_ended")} />
                      {line.outage.size ? <span className="opp-news-size">{`${line.outage.size.value} ${line.outage.size.unit}`}</span> : null}
                    </span>
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <footer className="nx-pf"><span>{t("opp.news.foot")}</span></footer>
    </section>
  );
}
