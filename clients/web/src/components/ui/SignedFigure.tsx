import type { ReactNode } from "react";

import { DirectionMark } from "./DirectionMark";
import { directionOf, signedClass } from "./dataGridModel";

/**
 * A signed market figure (a change on the day, a P&L, a position change) in its direction
 * colour, with the ▲/▼ glyph beside it. The colour is the reader's "Price colours" choice
 * (`--ds-direction-up/down`), never the only signal: the sign stays in the text and the glyph
 * in the markup. `value` is the sign the server or the model gave; zero or no value is neutral,
 * and so is `neutral` (a stale, delayed or published-daily figure keeps its own mark and takes
 * no direction colour).
 */
export function SignedFigure({
  value,
  neutral = false,
  glyph = true,
  className,
  children,
}: {
  value: number | null | undefined;
  neutral?: boolean;
  glyph?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const direction = neutral ? null : directionOf(value);
  const classes = [className, signedClass(value, neutral)].filter(Boolean).join(" ");
  return (
    <span className={classes || undefined} data-direction={direction ?? undefined}>
      {children}
      {glyph ? <DirectionMark direction={direction} /> : null}
    </span>
  );
}
