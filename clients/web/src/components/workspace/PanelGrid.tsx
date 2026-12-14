/**
 * The customisable workspace's grid and its arrange controls (reusable: a screen declares its
 * panels, `app/workspace/panelLayout.ts`, and renders them here).
 *
 * `PanelGrid` places each shown panel by its saved size on a 12-column grid, in reading order
 * (no dense packing, so the keyboard focus order is the visual order). In arrange mode each
 * panel gets a bar above it that is its handle and its menu: drag the bar to move the panel, or
 * use the buttons to move it earlier or later, up or down a row, make it narrower, wider,
 * shorter or taller, or hide it. The panel's own content is inert while arranging, so a click
 * never opens a drawer and Tab visits the bars, not every price. Every step is said in a polite
 * live region. Nothing here touches a figure: it only moves and sizes the panels it is given.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";

import {
  canResize,
  hidePanel,
  moveDown,
  moveEarlier,
  moveLater,
  moveTo,
  moveUp,
  placePanels,
  resize,
  showPanel,
  visiblePanels,
  type PanelLayout,
  type ScreenSpec,
} from "@/app/workspace/panelLayout";
import { Button, IconButton } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface PanelGridProps {
  spec: ScreenSpec;
  layout: PanelLayout;
  arranging: boolean;
  /** Each panel's element, by id; a panel with none is skipped. */
  panels: Readonly<Record<string, ReactNode>>;
  /** Each panel's name, already translated. */
  titles: Readonly<Record<string, string>>;
  /** A change to the arrangement and what to say about it. */
  onChange: (next: PanelLayout, said?: string) => void;
  t: Translate;
}

export function PanelGrid({ spec, layout, arranging, panels, titles, onChange, t }: PanelGridProps) {
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const shown = visiblePanels(layout).filter((entry) => panels[entry.id] !== undefined);

  const said = (next: PanelLayout, id: string): string => {
    const spot = placePanels(next, spec.columns).find((item) => item.id === id);
    const order = visiblePanels(next);
    return t("workspace.arrange.said_moved", {
      panel: titles[id] ?? id,
      row: spot?.row ?? 1,
      col: spot?.col ?? 1,
      place: order.findIndex((entry) => entry.id === id) + 1,
      count: order.length,
    });
  };
  const move = (id: string, next: PanelLayout) => {
    if (next === layout) onChange(layout, t("workspace.arrange.said_limit", { panel: titles[id] ?? id }));
    else onChange(next, said(next, id));
  };
  const size = (id: string, dCols: number, dRows: number) => {
    const next = resize(spec, layout, id, dCols, dRows);
    if (next === layout) {
      onChange(layout, t("workspace.arrange.said_limit", { panel: titles[id] ?? id }));
      return;
    }
    const entry = next.find((item) => item.id === id)!;
    onChange(next, t("workspace.arrange.said_sized", { panel: titles[id] ?? id, cols: entry.cols, rows: entry.rows }));
  };

  return (
    <div className="wsp-grid" data-wsp-grid="" data-arranging={arranging ? "" : undefined} style={{ gridTemplateColumns: `repeat(${spec.columns}, minmax(0, 1fr))` }}>
      {shown.map((entry) => {
        const name = titles[entry.id] ?? entry.id;
        const cellStyle = { gridColumn: `span ${Math.min(entry.cols, spec.columns)}`, gridRow: `span ${entry.rows}` };
        return (
          <div
            key={entry.id}
            className="wsp-cell"
            data-wsp-panel={entry.id}
            data-drop-target={over === entry.id && dragging !== entry.id ? "" : undefined}
            data-dragging={dragging === entry.id ? "" : undefined}
            style={cellStyle}
            onDragOver={arranging && dragging ? (event) => { event.preventDefault(); event.dataTransfer.dropEffect = "move"; setOver(entry.id); } : undefined}
            onDragLeave={arranging && dragging ? () => setOver((current) => (current === entry.id ? null : current)) : undefined}
            onDrop={arranging && dragging ? (event) => {
              event.preventDefault();
              const from = dragging;
              setDragging(null);
              setOver(null);
              if (from && from !== entry.id) move(from, moveTo(layout, from, entry.id));
            } : undefined}
          >
            {arranging ? (
              <div className="wsp-bar" role="group" aria-label={t("workspace.arrange.bar", { panel: name })} data-wsp-bar={entry.id}>
                <span
                  className="wsp-handle"
                  draggable
                  title={t("workspace.arrange.drag", { panel: name })}
                  onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = "move";
                    event.dataTransfer.setData("text/plain", entry.id);
                    setDragging(entry.id);
                  }}
                  onDragEnd={() => { setDragging(null); setOver(null); }}
                >
                  <span aria-hidden="true" className="wsp-grip">⋮⋮</span>
                  <strong className="wsp-name">{name}</strong>
                </span>
                <span className="wsp-tools" role="group" aria-label={t("workspace.arrange.group_move")}>
                  <IconButton icon="chevron-left" label={t("workspace.arrange.earlier", { panel: name })} onClick={() => move(entry.id, moveEarlier(layout, entry.id))} />
                  <IconButton icon="chevron-right" label={t("workspace.arrange.later", { panel: name })} onClick={() => move(entry.id, moveLater(layout, entry.id))} />
                  <IconButton icon="chevron-up" label={t("workspace.arrange.up", { panel: name })} onClick={() => move(entry.id, moveUp(layout, entry.id, spec.columns))} />
                  <IconButton icon="chevron-down" label={t("workspace.arrange.down", { panel: name })} onClick={() => move(entry.id, moveDown(layout, entry.id, spec.columns))} />
                </span>
                <span className="wsp-tools" role="group" aria-label={t("workspace.arrange.group_size")}>
                  <Button size="sm" variant="quiet" aria-label={t("workspace.arrange.narrower", { panel: name })} title={t("workspace.arrange.narrower", { panel: name })} disabled={!canResize(spec, layout, entry.id, -1, 0)} onClick={() => size(entry.id, -1, 0)}>↔−</Button>
                  <Button size="sm" variant="quiet" aria-label={t("workspace.arrange.wider", { panel: name })} title={t("workspace.arrange.wider", { panel: name })} disabled={!canResize(spec, layout, entry.id, 1, 0)} onClick={() => size(entry.id, 1, 0)}>↔+</Button>
                  <Button size="sm" variant="quiet" aria-label={t("workspace.arrange.shorter", { panel: name })} title={t("workspace.arrange.shorter", { panel: name })} disabled={!canResize(spec, layout, entry.id, 0, -1)} onClick={() => size(entry.id, 0, -1)}>↕−</Button>
                  <Button size="sm" variant="quiet" aria-label={t("workspace.arrange.taller", { panel: name })} title={t("workspace.arrange.taller", { panel: name })} disabled={!canResize(spec, layout, entry.id, 0, 1)} onClick={() => size(entry.id, 0, 1)}>↕+</Button>
                </span>
                <IconButton icon="close" label={t("workspace.arrange.hide", { panel: name })} onClick={() => onChange(hidePanel(layout, entry.id), t("workspace.arrange.said_hidden", { panel: name }))} />
              </div>
            ) : null}
            <div className="wsp-body" inert={arranging}>{panels[entry.id]}</div>
          </div>
        );
      })}
    </div>
  );
}

export interface ArrangeBarProps {
  spec: ScreenSpec;
  layout: PanelLayout;
  titles: Readonly<Record<string, string>>;
  said: string;
  /** Whether the arrangement already is the built-in one (Reset has nothing to do). */
  builtIn: boolean;
  onChange: (next: PanelLayout, said?: string) => void;
  onReset: () => void;
  onDone: () => void;
  t: Translate;
}

/** The strip over the grid while arranging: what to do, the hidden panels to add, Reset, Done. */
export function ArrangeBar({ layout, titles, said, builtIn, onChange, onReset, onDone, t }: ArrangeBarProps) {
  const hidden = layout.filter((entry) => entry.hidden);
  const everyHidden = visiblePanels(layout).length === 0;
  const ref = useRef<HTMLElement | null>(null);
  // Entering arrange mode puts the reader at its controls.
  useEffect(() => {
    ref.current?.focus();
  }, []);
  return (
    <section ref={ref} tabIndex={-1} className="wsp-arrange" aria-labelledby="wsp-arrange-title" data-wsp-arrange="">
      <div className="wsp-arrange-head">
        <h2 id="wsp-arrange-title">{t("workspace.arrange.title")}</h2>
        <span className="nx-meta wsp-arrange-help">{t("workspace.arrange.help")}</span>
        <span className="nx-ph-actions">
          <Button size="sm" variant="secondary" disabled={builtIn} onClick={onReset} data-wsp-reset="">{t("workspace.arrange.reset")}</Button>
          <Button size="sm" variant="primary" onClick={onDone} data-wsp-done="">{t("workspace.arrange.done")}</Button>
        </span>
      </div>
      <div className="wsp-hidden" role="group" aria-label={t("workspace.arrange.hidden_title")}>
        <strong>{t("workspace.arrange.hidden_title")}</strong>
        {hidden.length === 0 ? (
          <span className="nx-quiet">{t("workspace.arrange.hidden_none")}</span>
        ) : (
          hidden.map((entry) => (
            <Button key={entry.id} size="sm" variant="secondary" data-wsp-add={entry.id} onClick={() => onChange(showPanel(layout, entry.id), t("workspace.arrange.said_added", { panel: titles[entry.id] ?? entry.id }))}>
              {t("workspace.arrange.add", { panel: titles[entry.id] ?? entry.id })}
            </Button>
          ))
        )}
      </div>
      {everyHidden ? <p className="nx-quiet">{t("workspace.arrange.all_hidden")}</p> : null}
      <p className="ds-visually-hidden" role="status" aria-live="polite" data-wsp-said="">{said}</p>
    </section>
  );
}
