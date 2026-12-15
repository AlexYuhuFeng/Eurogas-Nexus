/**
 * Whether the map key starts open. The key explains the lines, so it is open by default; a
 * narrow panel starts with the labelled "Key" button instead so the key never covers the map.
 * The user's own choice, once made, wins and is remembered per user (browser storage).
 */
export const MAP_KEY_STORAGE = "egn.map.key";
/** Panels narrower than this (px) start with the key closed. */
export const MAP_KEY_NARROW_PX = 640;

export type MapKeyChoice = "open" | "closed";

export function readMapKeyChoice(storage: Pick<Storage, "getItem"> | null | undefined): MapKeyChoice | null {
  try {
    const value = storage?.getItem(MAP_KEY_STORAGE);
    return value === "open" || value === "closed" ? value : null;
  } catch {
    return null;
  }
}

export function writeMapKeyChoice(storage: Pick<Storage, "setItem"> | null | undefined, choice: MapKeyChoice): void {
  try {
    storage?.setItem(MAP_KEY_STORAGE, choice);
  } catch {
    // Storage may be unavailable (private mode); the key still works for this visit.
  }
}

/** Open unless the user chose otherwise; with no choice, open only on a panel wide enough. */
export function mapKeyStartsOpen(choice: MapKeyChoice | null, panelWidthPx: number): boolean {
  if (choice) return choice === "open";
  return panelWidthPx >= MAP_KEY_NARROW_PX;
}
