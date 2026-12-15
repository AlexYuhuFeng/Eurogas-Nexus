/**
 * The map's own controls (MAP-1), in one stack beside the zoom: fit to our positions and the key.
 * The map is flat and north-up (owner, 2026-11-26). The key holds symbology only (what each
 * mark means) for the layers on the map; counts, site lists and source notes are not its job.
 * The flows' gas day is chosen in the page's toolbar while flows are drawn, not over the map.
 */
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "@/components/ui/Icon";
import type { Translate } from "@/app/mapSceneCards";
import { mapKeyStartsOpen, readMapKeyChoice, writeMapKeyChoice } from "@/app/mapKeyPreference";

export interface MapSceneControlsProps {
  t: Translate;
  /** The layers on the map: the key lists only their marks. */
  activeLayers: readonly string[];
  /** Fit the map to our positions; absent when we hold none on the map. */
  onFitPositions?: () => void;
  /** The page's own key lines (pipelines, links, our flows), above the scene's. */
  keyExtra?: ReactNode;
}

export function MapSceneControls({
  t,
  activeLayers,
  onFitPositions,
  keyExtra,
}: MapSceneControlsProps) {
  const [open, setOpen] = useState(false);
  const anchor = useRef<HTMLSpanElement>(null);
  // Open by default (it explains the lines); closed on a narrow panel; the user's choice wins.
  useLayoutEffect(() => {
    const width = anchor.current?.closest(".gas-map")?.clientWidth ?? 1000;
    setOpen(mapKeyStartsOpen(readMapKeyChoice(window.localStorage), width));
  }, []);
  const toggle = () =>
    setOpen((value) => {
      writeMapKeyChoice(window.localStorage, value ? "closed" : "open");
      return !value;
    });
  const keyId = useId();
  const sites = activeLayers.includes("lng") || activeLayers.includes("network");
  // The scene's own marks, for what is on the map now.
  const legend = [
    sites && <li key="site"><span className="map-scene-swatch is-site" aria-hidden="true" />{t("map.scene.legend.site")}</li>,
    sites && <li key="site_none"><span className="map-scene-swatch is-site-none" aria-hidden="true" />{t("map.scene.legend.site_none")}</li>,
    activeLayers.includes("flows") && <li key="flow"><span className="map-scene-swatch is-flow" aria-hidden="true" />{t("map.scene.legend.flow")}</li>,
  ].filter(Boolean);

  return (
    <>
      {/* One quiet stack in the map's corner, beside the zoom: the map's own controls. */}
      {onFitPositions && (
      <div className="map-control-stack" role="group" aria-label={t("map.scene.controls")}>
          <button
            type="button"
            className="map-control-button"
            title={t("map.control.fit_positions")}
            aria-label={t("map.control.fit_positions")}
            onClick={onFitPositions}
          >
            <Icon name="locate-positions" />
          </button>
      </div>
      )}
      <span ref={anchor} hidden />
      {!open && (
        <button
          type="button"
          className="map-key-toggle"
          data-map-key-toggle
          aria-expanded={false}
          aria-controls={keyId}
          title={t("map.control.key")}
          onClick={toggle}
        >
          <Icon name="info" />
          {t("map.key.show")}
        </button>
      )}
      {open && (
        <div id={keyId} className="map-scene-key" role="region" aria-label={t("map.scene.key")} data-map-key>
          <button
            type="button"
            className="map-key-toggle is-open"
            data-map-key-toggle
            aria-expanded
            aria-controls={keyId}
            title={t("map.key.hide")}
            onClick={toggle}
          >
            <Icon name="info" />
            {t("map.key.show")}
          </button>
          {keyExtra}
          {legend.length > 0 && <ul className="map-scene-legend">{legend}</ul>}
        </div>
      )}
    </>
  );
}
