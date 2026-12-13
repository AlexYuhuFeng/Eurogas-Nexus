import { memo, useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useScreenFreshness } from "@/app/data/connection";
import { useInstantFormatter } from "@/app/time/useInstant";
import { DirectionMark } from "./DirectionMark";
import { nextFlash, type FlashState, type SortValue } from "./dataGridModel";

/**
 * A live value (UX R2): a neutral background flash on a real tick (off under reduced motion)
 * and the direction as a glyph that stays until the next tick. A change of instrument under
 * the same place (`identity`) is not a tick. Until the first tick an invisible glyph holds the
 * glyph's place, so a column of figures does not move when one of them ticks.
 *
 * Performance: transitions are computed synchronously via a ref during render instead of a
 * post-render `useEffect` + `setState`, cutting React render work in half on every live tick.
 */
export const LiveValue = memo(function LiveValue({
  watch,
  identity,
  children,
  tone = "neutral",
  quiet = false,
  staleLabel = null,
}: {
  watch: SortValue;
  identity: string;
  children: ReactNode;
  tone?: "neutral" | "direction";
  quiet?: boolean;
  staleLabel?: string | null;
}) {
  const stateRef = useRef<FlashState | null>(null);
  const state = nextFlash(stateRef.current, identity, watch);
  stateRef.current = state;
  const freshness = useScreenFreshness();
  const { t } = useTranslation();
  const format = useInstantFormatter();
  const ticked = state.identity === identity && state.count > 0 && !quiet && !staleLabel;
  if (freshness.current && staleLabel) {
    return (
      <span className="ds-cell-flash" data-stale="quote">
        {children}
        <span className="ds-direction ds-stale-mark" title={staleLabel} role="img" aria-label={staleLabel} />
      </span>
    );
  }
  if (!freshness.current) {
    const time = freshness.since !== null ? format(freshness.since)?.text ?? "" : "";
    const label = time ? t("stale.value_since", { time }) : t("stale.value");
    return (
      <span className="ds-cell-flash" data-stale={freshness.reason}>
        {children}
        <span className="ds-direction ds-stale-mark" title={label} role="img" aria-label={label} />
      </span>
    );
  }
  return (
    <span
      className="ds-cell-flash"
      data-flash={ticked ? (state.count % 2 ? "a" : "b") : undefined}
      data-flash-tone={ticked && tone === "direction" && state.direction ? state.direction : undefined}
    >
      {children}
      {ticked && state.direction ? (
        <DirectionMark direction={state.direction} announce />
      ) : (
        <span className="ds-direction" data-direction="none" aria-hidden="true" />
      )}
    </span>
  );
});
