/**
 * Runs a React hook in Node without a DOM (the probe of `answerBarReference.test.ts`, shared):
 * state, refs, memos and effects behave as React's do for one component, effects run after each
 * render, and `unmount()` runs every cleanup. `renders` counts the renders, and
 * `useSyncExternalStore` subscribes for real (re-rendering on a changed snapshot), so a test can
 * count what a hook holds attached and what it re-renders for.
 */
import React from "react";

const REACT_INTERNALS = (
  React as unknown as {
    __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE?: { H: unknown };
  }
).__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE;

if (!REACT_INTERNALS) {
  throw new Error("React 19 internals required for hook probe");
}

function sameDeps(left: readonly unknown[] | undefined, right: readonly unknown[] | undefined): boolean {
  return Boolean(left && right && left.length === right.length && left.every((value, i) => Object.is(value, right[i])));
}

interface HookSlot {
  kind: "state" | "ref" | "memo" | "effect";
  value?: unknown;
  current?: unknown;
  deps?: unknown[] | null;
}

export class HookProbe<P, R> {
  private readonly fn: (props: P) => R;
  private props: P;
  private hooks: HookSlot[] = [];
  private effects = new Map<number, (() => void) | void>();
  private scheduled: Array<{ index: number; create: () => void | (() => void) }> = [];
  private hookIndex = 0;
  private unmounted = false;
  private flushing = false;
  public current!: R;
  /** How many times the hook has rendered. */
  public renders = 0;
  private stores = new Map<number, { subscribe: unknown; unsubscribe: () => void }>();

  constructor(fn: (props: P) => R, initialProps: P) {
    this.fn = fn;
    this.props = initialProps;
    this.render();
  }

  update(nextProps: P): R {
    this.props = nextProps;
    this.render();
    return this.current;
  }

  unmount(): void {
    this.unmounted = true;
    for (const cleanup of this.effects.values()) {
      if (typeof cleanup === "function") cleanup();
    }
    this.effects.clear();
    for (const store of this.stores.values()) store.unsubscribe();
    this.stores.clear();
  }

  private render(): void {
    if (this.unmounted) return;
    this.renders += 1;
    this.hookIndex = 0;
    this.scheduled = [];
    const previous = REACT_INTERNALS!.H;
    REACT_INTERNALS!.H = {
      useState: (initial: unknown) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        if (!slot) {
          slot = {
            kind: "state",
            value: typeof initial === "function" ? (initial as () => unknown)() : initial,
          };
          this.hooks[index] = slot;
        }
        const setState = (next: unknown) => {
          if (this.unmounted) return;
          const value = typeof next === "function" ? (next as (prev: unknown) => unknown)(slot!.value) : next;
          if (Object.is(value, slot!.value)) return;
          slot!.value = value;
          this.render();
        };
        return [slot.value, setState];
      },
      useReducer: (reducer: (s: unknown, a: unknown) => unknown, arg: unknown, init?: (a: unknown) => unknown) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        if (!slot) {
          slot = { kind: "state", value: init ? init(arg) : arg };
          this.hooks[index] = slot;
        }
        const dispatch = (action: unknown) => {
          if (this.unmounted) return;
          const next = reducer(slot!.value, action);
          if (Object.is(next, slot!.value)) return;
          slot!.value = next;
          this.render();
        };
        return [slot.value, dispatch];
      },
      useRef: (initial: unknown) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        if (!slot) {
          slot = { kind: "ref", current: initial };
          this.hooks[index] = slot;
        }
        return slot;
      },
      useMemo: (factory: () => unknown, deps?: unknown[]) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        if (!slot || deps === undefined || !sameDeps(slot.deps ?? undefined, deps)) {
          slot = { kind: "memo", value: factory(), deps: deps ? deps.slice() : null };
          this.hooks[index] = slot;
        }
        return slot.value;
      },
      useCallback: (cb: unknown, deps?: unknown[]) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        if (!slot || deps === undefined || !sameDeps(slot.deps ?? undefined, deps)) {
          slot = { kind: "memo", value: cb, deps: deps ? deps.slice() : null };
          this.hooks[index] = slot;
        }
        return slot.value;
      },
      useEffect: (create: () => void | (() => void), deps?: unknown[]) => {
        const index = this.hookIndex++;
        let slot = this.hooks[index];
        const first = !slot;
        if (first) {
          slot = { kind: "effect", deps: null };
          this.hooks[index] = slot;
        }
        const changed = first || deps === undefined || slot.deps === null || !sameDeps(slot.deps, deps);
        if (!changed) return;
        slot.deps = deps ? deps.slice() : null;
        this.scheduled.push({ index, create });
      },
      useLayoutEffect: () => {},
      useInsertionEffect: () => {},
      useSyncExternalStore: (subscribe: (listener: () => void) => () => void, getSnapshot: () => unknown) => {
        const index = this.hookIndex++;
        const value = getSnapshot();
        const held = this.stores.get(index);
        if (!held || held.subscribe !== subscribe) {
          held?.unsubscribe();
          let seen = value;
          const unsubscribe = subscribe(() => {
            const next = getSnapshot();
            if (Object.is(next, seen)) return;
            seen = next;
            this.render();
          });
          this.stores.set(index, { subscribe, unsubscribe });
        }
        return value;
      },
      useDebugValue: () => {},
      useContext: (ctx: { _currentValue: unknown }) => ctx._currentValue,
      useId: () => `:answer-${this.hookIndex++}:`,
      useTransition: () => [false, (cb: () => void) => cb()],
      useDeferredValue: (v: unknown) => v,
      useImperativeHandle: () => {},
    };
    try {
      this.current = this.fn(this.props);
    } finally {
      REACT_INTERNALS!.H = previous;
    }
    if (this.flushing) return;
    this.flushing = true;
    try {
      while (this.scheduled.length > 0) {
        const batch = this.scheduled.splice(0);
        for (const item of batch) {
          const prevCleanup = this.effects.get(item.index);
          if (typeof prevCleanup === "function") prevCleanup();
          const nextCleanup = item.create();
          if (typeof nextCleanup === "function") this.effects.set(item.index, nextCleanup);
          else this.effects.delete(item.index);
        }
      }
    } finally {
      this.flushing = false;
    }
  }
}
