import type { RefObject } from "react";
import { Popup, type Map as MapLibreMap } from "maplibre-gl";

/** Looks up the hover card's markup for an opportunity id; null when there is none to show. */
export type OpportunityHoverHtml = (opportunityId: string) => string | null;

/**
 * Hovering a layer's line shows the opportunity's card (what it is, its state, figure and
 * window) in a popup that follows the pointer, and the pointer becomes a hand; the click handler
 * stays the layer's own. Returns the popup so the caller can close it when the layer is hidden.
 */
export function attachOpportunityHover(
  map: MapLibreMap,
  layerId: string,
  htmlFor: RefObject<OpportunityHoverHtml | undefined>,
  /** The feature property holding the id (an opportunity's by default; a corridor's `id`). */
  idProperty = "opportunity_id",
): Popup {
  const popup = new Popup({ closeButton: false, closeOnClick: false, offset: 10, maxWidth: "300px" });
  let shownId = "";
  map.on("mousemove", layerId, (event) => {
    const id = String(event.features?.[0]?.properties?.[idProperty] ?? "");
    if (!id) return;
    map.getCanvas().style.cursor = "pointer";
    if (id !== shownId) {
      const html = htmlFor.current?.(id);
      if (!html) return;
      shownId = id;
      popup.setLngLat(event.lngLat).setHTML(html).addTo(map);
    } else {
      popup.setLngLat(event.lngLat);
    }
  });
  map.on("mouseleave", layerId, () => {
    shownId = "";
    popup.remove();
    map.getCanvas().style.cursor = "";
  });
  return popup;
}
