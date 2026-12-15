/**
 * Infrastructure icons for the live map, drawn once on a canvas and registered with MapLibre.
 *
 * Shape tells the kind of asset at a glance, colour its family, the way a ride-hailing map
 * tells a pickup from a drop-off: production (triangle, platform; ring, field; hexagon,
 * processing), LNG (rounded square), storage (square), compression (diamond) and gas-fired
 * power (circle). Drawn locally so no icon font or sprite service is needed, which keeps
 * the map working offline and in mainland China.
 */
import { iconFamilyColours } from "./mapPalette.ts";

export type IconShape = "triangle" | "ring" | "hexagon" | "rounded-square" | "square" | "diamond" | "circle";

export const FACILITY_ICON: Record<string, { shape: IconShape; family: "production" | "lng" | "storage" | "network" | "power" }> = {
  production_platform: { shape: "triangle", family: "production" },
  field: { shape: "ring", family: "production" },
  processing_plant: { shape: "hexagon", family: "production" },
  liquefaction: { shape: "rounded-square", family: "lng" },
  lng_terminal: { shape: "rounded-square", family: "lng" },
  storage: { shape: "square", family: "storage" },
  compressor: { shape: "diamond", family: "network" },
  border_point: { shape: "diamond", family: "network" },
  power_plant: { shape: "circle", family: "power" },
};

/** Each family's colour by token role (app/mapPalette.ts). */
export const ICON_FAMILY_COLOURS = { light: iconFamilyColours("light"), dark: iconFamilyColours("dark") } as const;

/** MapLibre image id for a facility type in a theme. */
export function facilityIconId(facilityType: string, theme: "light" | "dark"): string {
  return `infra-${FACILITY_ICON[facilityType] ? facilityType : "power_plant"}-${theme}`;
}

const SIZE = 28; // logical px; registered at pixelRatio 2 for crisp edges

function path(context: CanvasRenderingContext2D, shape: IconShape, c: number, r: number): void {
  context.beginPath();
  const polygon = (points: Array<[number, number]>) => {
    points.forEach(([x, y], index) => (index ? context.lineTo(x, y) : context.moveTo(x, y)));
    context.closePath();
  };
  if (shape === "triangle") polygon([[c, c - r], [c + r * 0.95, c + r * 0.7], [c - r * 0.95, c + r * 0.7]]);
  else if (shape === "diamond") polygon([[c, c - r], [c + r, c], [c, c + r], [c - r, c]]);
  else if (shape === "square") polygon([[c - r * 0.8, c - r * 0.8], [c + r * 0.8, c - r * 0.8], [c + r * 0.8, c + r * 0.8], [c - r * 0.8, c + r * 0.8]]);
  else if (shape === "hexagon") polygon(Array.from({ length: 6 }, (_, i) => [c + r * Math.cos((Math.PI / 3) * i), c + r * Math.sin((Math.PI / 3) * i)] as [number, number]));
  else if (shape === "rounded-square") context.roundRect(c - r * 0.85, c - r * 0.85, r * 1.7, r * 1.7, r * 0.45);
  else context.arc(c, c, r * 0.85, 0, Math.PI * 2);
}

/** Draw one icon; returns ImageData or null where no canvas exists (tests, SSR). */
export function drawFacilityIcon(facilityType: string, theme: "light" | "dark"): ImageData | null {
  if (typeof document === "undefined") return null;
  const spec = FACILITY_ICON[facilityType] ?? FACILITY_ICON.power_plant;
  const colours = ICON_FAMILY_COLOURS[theme];
  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = SIZE * scale;
  canvas.height = SIZE * scale;
  const context = canvas.getContext("2d");
  if (!context) return null;
  context.scale(scale, scale);
  const c = SIZE / 2;
  // Halo first so the icon stays legible on any basemap.
  path(context, spec.shape, c, 11);
  context.fillStyle = colours.halo;
  context.fill();
  path(context, spec.shape, c, 8.5);
  if (spec.shape === "ring") {
    context.lineWidth = 3;
    context.strokeStyle = colours[spec.family];
    context.stroke();
  } else {
    context.fillStyle = colours[spec.family];
    context.fill();
  }
  return context.getImageData(0, 0, SIZE * scale, SIZE * scale);
}

/** MapLibre image id of a vessel mark: with a heading (an arrow) or without (a dot). */
export function vesselIconId(kind: "heading" | "still", owner: "own" | "market", theme: "light" | "dark"): string {
  return `vessel-${kind}-${owner}-${theme}`;
}

/**
 * A vessel: a navigation arrow pointing up (the map rotates it to the reported heading), or a
 * dot when no heading is known, never pointed at its destination. A halo keeps it legible on
 * any basemap. Returns null where no canvas exists (tests, SSR).
 */
export function drawVesselIcon(kind: "heading" | "still", colour: string, halo: string): ImageData | null {
  if (typeof document === "undefined") return null;
  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = SIZE * scale;
  canvas.height = SIZE * scale;
  const context = canvas.getContext("2d");
  if (!context) return null;
  context.scale(scale, scale);
  const c = SIZE / 2;
  const arrow = (r: number) => {
    context.beginPath();
    context.moveTo(c, c - r);
    context.lineTo(c + r * 0.78, c + r * 0.8);
    context.lineTo(c, c + r * 0.38);
    context.lineTo(c - r * 0.78, c + r * 0.8);
    context.closePath();
  };
  if (kind === "heading") {
    arrow(11.5);
    context.fillStyle = halo;
    context.fill();
    arrow(8.5);
  } else {
    context.beginPath();
    context.arc(c, c, 7.5, 0, Math.PI * 2);
    context.fillStyle = halo;
    context.fill();
    context.beginPath();
    context.arc(c, c, 5.5, 0, Math.PI * 2);
  }
  context.fillStyle = colour;
  context.fill();
  return context.getImageData(0, 0, SIZE * scale, SIZE * scale);
}

/** MapLibre image id of a corridor's direction arrowhead. */
export function corridorArrowId(theme: "light" | "dark"): string {
  return `corridor-arrow-${theme}`;
}

/**
 * A filled arrowhead pointing right (east), with a halo: MapLibre turns it along the line, so
 * it reads as the line's direction, never as a stray stroke. Null where no canvas exists.
 */
export function drawCorridorArrow(colour: string, halo: string): ImageData | null {
  if (typeof document === "undefined") return null;
  const scale = 2;
  const size = 16;
  const canvas = document.createElement("canvas");
  canvas.width = size * scale;
  canvas.height = size * scale;
  const context = canvas.getContext("2d");
  if (!context) return null;
  context.scale(scale, scale);
  const head = (grow: number) => {
    context.beginPath();
    context.moveTo(size - 1 + grow, size / 2);
    context.lineTo(2 - grow, size / 2 - 5.5 - grow);
    context.lineTo(5, size / 2);
    context.lineTo(2 - grow, size / 2 + 5.5 + grow);
    context.closePath();
  };
  head(1.2);
  context.fillStyle = halo;
  context.fill();
  head(0);
  context.fillStyle = colour;
  context.fill();
  return context.getImageData(0, 0, size * scale, size * scale);
}
