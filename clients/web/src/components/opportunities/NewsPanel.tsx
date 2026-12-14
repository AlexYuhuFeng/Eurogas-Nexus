/**
 * The Opportunities screen's News panel: the news items held, newest first, each with its source
 * and time; an item that touches the book is marked, and a click opens the item's detail drawer
 * (`NewsItemDetail`: source and terms, what it touches in the book, related items). The panel is
 * hidden until a person adds it in arrange mode. Pure presentation of `GET /api/news` (the
 * ordering and the mark are in `app/model/newsPanelModel.ts`); nothing is read here that the
 * screen did not already read, and a licensed headline service is never read (rule 18).
 */
import type { NewsLine } from "@/app/model/newsPanelModel";
import { Button, Instant, Skeleton, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface NewsPanelProps {
  lines: readonly NewsLine[];
  loading: boolean;
  failed: boolean;
  t: Translate;
  onRetry: () => void;
  onOpen: (line: NewsLine) => void;
}

export function NewsPanel({ lines, loading, failed, t, onRetry, onOpen }: NewsPanelProps) {
  return (
    <section className="nx-pnl opp-news" aria-labelledby="opp-news-title" data-opp-panel="news">
      <header className="nx-ph">
        <h2 id="opp-news-title">{t("opp.news.title")}</h2>
        <span className="nx-meta">{t("opp.news.meta")}</span>
      </header>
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
          <p className="nx-quiet" data-news-empty="">{t("opp.news.empty")}</p>
        ) : (
          <ul className="opp-news-list" data-news-list={lines.length}>
            {lines.map((line) => (
              <li key={line.id} data-news-id={line.id} data-touches-book={line.touchesBook ? "true" : undefined}>
                <button type="button" className="opp-news-item" onClick={() => onOpen(line)} aria-label={t("opp.news.open", { title: line.title })}>
                  <span className="opp-news-title">{line.title}</span>
                  <span className="opp-news-meta">
                    <span className="opp-news-source">{line.publisher}</span>
                    <span aria-hidden="true">·</span>
                    <Instant value={line.at} date="auto" fallback={t("news.time_unknown")} />
                    {line.touchesBook ? <StatusBadge tone="info" className="opp-news-book">{t("opp.news.touches")}</StatusBadge> : null}
                  </span>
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
