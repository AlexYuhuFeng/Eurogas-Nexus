/**
 * No stylesheet keeps rules for classes that no source file names or builds
 * (scripts/cssDeadSelectors.mjs). Wave 21C removed the 123 such classes there were; when a
 * component stops using a class, its rules go with it.
 */
import assert from "node:assert/strict";
import test from "node:test";

import { findDeadClasses, isDead, selectorClasses } from "../scripts/cssDeadSelectors.mjs";

test("every stylesheet class is named or built by the web source", () => {
  assert.deepEqual(findDeadClasses(), {});
});

test("the check reports a class only when nothing could name or build it", () => {
  const vocabulary = {
    tokens: new Set(["resource-pool-summary", "is-", "status"]),
    prefixes: new Set(["settings-"]),
  };
  assert.equal(isDead("resource-path-card", vocabulary), true);
  assert.equal(isDead("resource-pool-detail", vocabulary), false, "shares the stem resource-pool");
  assert.equal(isDead("is-up", vocabulary), false, "built as is-${direction}");
  assert.equal(isDead("settings-overview-panel", vocabulary), false, "built as settings-${group}-panel");
  assert.equal(isDead("maplibregl-ctrl-bottom-right", vocabulary), false, "MapLibre's own class");
  assert.equal(isDead("sidebar", vocabulary), true);
});

test("a class only inside :not(...) does not count, since the selector still matches", () => {
  const css = ".a:not(:has(.gone)) .b, .c:not(.d) { color: var(--ds-text); }\n@media (width < 10px) { .e {} }";
  assert.deepEqual([...selectorClasses(css)].sort(), ["a", "b", "c", "e"]);
});
