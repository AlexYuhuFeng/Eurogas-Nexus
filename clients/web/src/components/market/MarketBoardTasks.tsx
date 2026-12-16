/**
 * The Desk tasks that show the live board, each reading the store by selector.
 *
 * `MarketCockpit` (the frame: header, context strip, task switch) used to hand these screens the
 * whole store's quotes and a five-second clock, so every quote flush and every clock step
 * re-rendered the frame and everything beside the active task. The quotes, the markets and the
 * clock are read here instead, at the screen that draws them, and the frame subscribes to none
 * of them (app/hooks/apiSlices.ts states the layering).
 */
import { lazy, Suspense, useState } from "react";
import { useApiStore } from "@/stores/api";
import { pricesReadState } from "@/app/model/opportunitiesScreenModel";
import { useNow } from "@/app/data/connection";
import { readStoredDensity } from "@/app/model/density";
import { Skeleton } from "@/components/ui";
import type { OppTarget } from "@/components/opportunities/OpportunitiesScreen";
import type { OpsTarget } from "@/components/operations/OperationsScreen";

const OpportunitiesScreen = lazy(() =>
  import("@/components/opportunities/OpportunitiesScreen").then((m) => ({
    default: m.OpportunitiesScreen,
  })),
);
const OperationsScreen = lazy(() =>
  import("@/components/operations/OperationsScreen").then((m) => ({
    default: m.OperationsScreen,
  })),
);

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Desk -> Board: the trader's one screen. The quotes, loading state and clock are its own. */
export function OpportunitiesBoardTask({
  t,
  canSeeBook,
  administers,
  onOpen,
}: {
  t: Translate;
  canSeeBook: boolean;
  administers: boolean;
  onOpen: (target: OppTarget) => void;
}) {
  // The board ages each quote against its source's cadence: a five-second clock.
  const nowMs = useNow(5_000);
  const quotes = useApiStore((state) => state.marketQuotes);
  const markets = useApiStore((state) => state.normalizedMarkets);
  // Where the prices read stands (app/model/opportunitiesScreenModel.ts `pricesReadState`): the
  // market lane's own read in flight, else, until the first reads answer, the time the board
  // started waiting. It says "reading", then "slow" with a retry, or "failed" - never "reading"
  // for good, and never "no source" before an answer says so.
  const [waitingSince] = useState(() => Date.now());
  const hasQuotes = useApiStore((state) => state.marketQuotes.length > 0);
  const readStartedAtMs = useApiStore((state) => state.marketReadStartedAtMs);
  // The quotes' own read failed (review item 16), not another panel's.
  const failed = useApiStore(
    (state) => Boolean(state.endpointErrors?.marketQuotes || state.endpointErrors?.marketContext),
  );
  const firstReadPending = useApiStore(
    (state) => state.marketContext === null && (state.workspaceLoading || state.workspaceLoadsCommitted === 0),
  );
  const retryPrices = useApiStore((state) => state.retryMarketData);
  const read = pricesReadState({
    hasQuotes,
    pendingSinceMs: readStartedAtMs ?? (firstReadPending && !failed ? waitingSince : null),
    failed,
    nowMs,
  });
  return (
    <Suspense fallback={<Skeleton label={t("board.loading")} rows={4} />}>
      <OpportunitiesScreen
        quotes={quotes}
        markets={markets}
        quotesLoading={read === "reading" || read === "slow"}
        quotesFailed={read === "failed"}
        quotesSlow={read === "slow"}
        onRetryPrices={() => void retryPrices()}
        nowMs={nowMs}
        t={t}
        canSeeBook={canSeeBook}
        compact={readStoredDensity() === "compact"}
        administers={administers}
        onOpen={onOpen}
      />
    </Suspense>
  );
}

/** Operations -> My gas day: the screen's own five-second clock; it reads no quotes itself. */
export function OperationsBoardTask({
  t,
  onOpen,
}: {
  t: Translate;
  onOpen: (target: OpsTarget) => void;
}) {
  const nowMs = useNow(5_000);
  const permissions = useApiStore((state) => state.currentUser?.permissions);
  return (
    <Suspense fallback={<Skeleton label={t("board.loading")} rows={4} />}>
      <OperationsScreen
        t={t}
        nowMs={nowMs}
        permissions={permissions}
        compact={readStoredDensity() === "compact"}
        onOpen={onOpen}
      />
    </Suspense>
  );
}
