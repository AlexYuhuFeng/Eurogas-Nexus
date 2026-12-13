/**
 * NEWS-1: one news item from a registered public source (REMIT messages the platform holds,
 * official feeds whose terms permit reuse), opened in Board's drawer from its line under "Just
 * happened". It shows the publisher and time with the source link and its terms, the exposures it
 * touches, related items and the note "what this means for my book": the rule note, each sentence
 * citing its lines; on request, the AI note, shown only when every sentence passed the grounding
 * check, and labelled. The item's headline is the drawer's title, so it is not repeated here.
 * Decision support: nothing is traded, nominated or sent.
 */
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type NewsNoteDTO } from "@/api/client";
import { useCachedRead } from "@/app/data/readCache";
import { isAiNote, noteSentences, noteStatusKey, safeHref } from "@/app/model/newsModel";
import { Button, Instant, Skeleton, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

function NoteView({ note, t }: { note: NewsNoteDTO; t: Translate }) {
  const sentences = noteSentences(note);
  const status = noteStatusKey(note);
  return (
    <section className="news-note" data-note-basis={note.basis} aria-label={t("news.note.title")}>
      <header className="news-note-head">
        <strong>{t("news.note.title")}</strong>
        {isAiNote(note) ? (
          <StatusBadge tone="info" title={note.ai.prompt_version ?? undefined}>
            {note.label}
          </StatusBadge>
        ) : (
          <StatusBadge tone="neutral">{t("news.note.rule_label")}</StatusBadge>
        )}
      </header>
      <ol className="news-note-sentences">
        {sentences.map((sentence, index) => (
          <li key={index}>
            {sentence.text}{" "}
            {sentence.citations.map((citation) =>
              citation.href ? (
                <a key={citation.id} className="news-cite" href={citation.href} target="_blank" rel="noopener noreferrer" title={citation.title}>
                  [{citation.id}]
                </a>
              ) : (
                <span key={citation.id} className="news-cite" title={citation.title}>
                  [{citation.id}]
                </span>
              ),
            )}
          </li>
        ))}
      </ol>
      <details className="news-note-lines">
        <summary>{t("news.note.lines")}</summary>
        <dl>
          {note.citations.map((citation) => (
            <div key={citation.id}>
              <dt>{citation.id}</dt>
              <dd>{citation.text}</dd>
            </div>
          ))}
        </dl>
      </details>
      {status && <p className="news-muted">{t(status)}</p>}
      <p className="news-muted">{t("news.advisory")}</p>
    </section>
  );
}

export function NewsItemDetail({ itemId, t }: { itemId: string; t: Translate }) {
  const { i18n } = useTranslation();
  const read = useCachedRead(`/news/${itemId}`, (signal) => api.newsItem(itemId, { signal }));
  const [aiNote, setAiNote] = useState<NewsNoteDTO | null>(null);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const item = read.data?.data;
  if (read.error && !item) return <p className="news-error" role="alert">{t("news.load_failed")}</p>;
  if (!item) return <Skeleton label={t("news.loading")} rows={5} variant="text" />;
  const href = safeHref(item.url);
  const ask = () => {
    setAsking(true);
    setError(null);
    api
      .newsNote(itemId, (i18n.language ?? "").toLowerCase().startsWith("zh") ? "zh-CN" : "en")
      .then((response) => setAiNote(response.data))
      .catch((caught: unknown) => setError(caught instanceof Error ? caught.message : String(caught)))
      .finally(() => setAsking(false));
  };
  return (
    <article className="news-detail" data-news-item={item.item_id}>
      <p className="news-meta">
        {item.publisher} · <Instant value={item.published_at_utc} date="always" fallback={t("news.time_unknown")} />
        {href && (
          <>
            {" · "}
            <a href={href} target="_blank" rel="noopener noreferrer">
              {t("news.open_source")}
            </a>
          </>
        )}
      </p>
      {item.summary && <p className="news-summary">{item.summary}</p>}
      <p className="news-muted">
        {t("news.source_terms", { source: item.source?.title ?? item.source_title, licence: item.licence_note })}
      </p>
      <section className="news-exposures" aria-label={t("news.exposures")}>
        <strong>{t("news.exposures")}</strong>
        {item.book_hidden ? (
          <p className="news-muted">{t("news.book_hidden")}</p>
        ) : item.linked_exposures.length === 0 ? (
          <p className="news-muted">{t("news.no_exposures")}</p>
        ) : (
          <ul>
            {item.linked_exposures.map((match) => (
              <li key={`${match.kind}:${match.ref}`} data-exposure-kind={match.kind}>
                <StatusBadge tone="watch">{t(`news.role.${match.role}`)}</StatusBadge> {match.figure}
                <span className="news-muted"> · {match.reason}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      {item.related.length > 0 && (
        <section className="news-related" aria-label={t("news.related")}>
          <strong>{t("news.related")}</strong>
          <ul>
            {item.related.map((other) => (
              <li key={other.item_id}>
                {other.publisher}: {other.title}
              </li>
            ))}
          </ul>
        </section>
      )}
      <NoteView note={aiNote ?? item.note} t={t} />
      {error && <p className="news-error" role="alert">{error}</p>}
      {!aiNote && (
        <div className="news-actions">
          <Button variant="secondary" size="sm" loading={asking} disabled={asking} onClick={ask}>
            {t("news.note.ask")}
          </Button>
          <span className="news-muted">{t("news.note.ask_hint")}</span>
        </div>
      )}
    </article>
  );
}
