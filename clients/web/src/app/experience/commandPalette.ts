/**
 * Command palette and keyboard interaction model (Architecture V2 Wave 1).
 *
 * Architecture V2 section 3 of
 * the product-experience rules (docs/product/UX_REFERENCE.md) lists the
 * command palette as a persistent cross-product element, and the W0-01 client
 * inventory records that no palette or global keyboard model exists today.
 *
 * Wave 1 fixes the contract: the command set is *derived* from the navigation
 * registry, the canonical AI actions and the shell utilities rather than maintained
 * as a second, drifting list of product surfaces. A command carries where it belongs
 * and what it does, never what it is allowed to do; capability questions stay with
 * the backend.
 *
 * Keyboard grammar: the palette uses Ctrl/Cmd+K, which the existing tab keyboard
 * model (`clients/web/src/components/ui/tabKeyboard.ts`) does not claim, and Escape
 * closes without side effects. The registry is pure data so Wave 9 can render it
 * without re-deciding any of this.
 */

import {
  primaryWorkspaces,
  type PrimaryWorkspaceId,
} from "../navigation/productNavigation.ts";
import { workspacePageIds, type WorkspacePageId } from "../../workspaceNavigation.ts";
import { registeredViews } from "../navigation/viewRegistry.ts";
import {
  GO_TO_SHORTCUTS,
  NAVIGATION_SHORTCUT_COMMANDS,
  PRODUCT_MODES,
  isModePage,
  type ModeId,
} from "../navigation/modeNavigation.ts";
import { actionPlacement, detailPlacement, type ActionConsequence } from "./actionGeography.ts";
import { ADMINISTRATION_CAPABILITIES } from "./experienceProfile.ts";
import { aiActionIsAvailable, aiActions } from "./aiActions.ts";
import type {
  ActionPlacement,
  AiActionKind,
  InspectorSubjectKind,
} from "./vocabulary.ts";

export type PaletteCommandGroup = "navigate" | "glossary" | "inspect" | "ai" | "utility";

export interface PaletteCommand {
  readonly id: string;
  readonly group: PaletteCommandGroup;
  /**
   * What a navigation result is: a working mode (opens at its first task the caller can use)
   * or a task within one. Shown beside the label, so "Deals" (mode) and "Deals · Evaluate"
   * (task), which open the same screen, read as two different things.
   */
  readonly kind?: "mode" | "task";
  /** Translation key; navigation commands reuse the existing `nav.*` vocabulary. */
  readonly labelKey: string;
  readonly consequence: ActionConsequence;
  readonly placement: ActionPlacement;
  /** A literal label (a glossary term) used instead of translating `labelKey`. */
  readonly label?: string;
  /** A second translation key shown after the first ("Sources · Catalog"). */
  readonly subLabelKey?: string;
  /** Extra words that find this command (a term's aliases, in either language). */
  readonly keywords?: readonly string[];
  /**
   * Translation keys of earlier names (Market, Portfolio, Decision Center, Exposure …): the
   * palette still finds a destination by the name it had before the four modes (WF-05).
   */
  readonly aliasKeys?: readonly string[];
  readonly target: {
    /** A glossary term to open the glossary at. */
    readonly term?: string;
    readonly page?: WorkspacePageId;
    /** A sub-view of `page` from the view registry (#31). */
    readonly view?: string;
    readonly primary?: PrimaryWorkspaceId;
    /** A working mode (Desk, Deals, Book, Research), and the task within it. */
    readonly mode?: ModeId;
    readonly modeTask?: string;
    readonly aiAction?: AiActionKind;
    readonly inspector?: InspectorSubjectKind;
    readonly utility?:
      | "access-identity"
      | "sign-out"
      | "brief-morning"
      | "brief-eod"
      | "report-problem"
      | "help"
      | "pop-out"
      | "multi-monitor-layout"
      | "link-channel-1"
      | "link-channel-2"
      | "link-channel-3"
      | "link-channel-4"
      | "unlink-window"
      | "reading-large"
      | "reading-standard"
      | "arrange-panels";
    /** A cargo to open on Desk · Cargoes (QA-L-05). */
    readonly cargo?: string;
    /** A board contract to open in Opportunities' contract drawer ("M1:TTF"; hub optional). */
    readonly contract?: string;
    /** A counterparty to open in Book · Limits. */
    readonly counterparty?: string;
    /** A part of Operations to open: its instruction sheet or its capacity panel (review T5). */
    readonly ops?: "sheet" | "capacity";
  };
  /** Found by a query only, never listed for an empty one (a glossary term, a cargo, a hub). */
  readonly findOnly?: boolean;
}

/** The facts of a cargo the palette finds it by. */
export interface PaletteCargo {
  readonly cargo_id: string;
  readonly vessel_name?: string | null;
  readonly vessel_imo?: string | null;
  readonly destination_terminal?: string | null;
}

/**
 * The book's cargoes as palette results (QA-L-05): a cargo id, vessel name or IMO number opens
 * that cargo's plan on Desk · Cargoes. Offered where the Cargoes task is.
 */
export function cargoCommands(cargoes: readonly PaletteCargo[]): PaletteCommand[] {
  return cargoes.map((cargo) => ({
    id: `cargo.${cargo.cargo_id}`,
    group: "navigate" as const,
    kind: "task" as const,
    labelKey: "nav.area.operations.cargoes",
    label: cargo.vessel_name ? `${cargo.cargo_id} · ${cargo.vessel_name}` : cargo.cargo_id,
    keywords: [cargo.cargo_id, cargo.vessel_name, cargo.vessel_imo, cargo.vessel_imo ? `IMO ${cargo.vessel_imo}` : null, cargo.destination_terminal]
      .filter((word): word is string => Boolean(word)),
    consequence: "read" as const,
    placement: actionPlacement("read"),
    findOnly: true,
    target: { mode: "operations" as ModeId, modeTask: "cargoes", page: "market" as WorkspacePageId, view: "cargoes", cargo: cargo.cargo_id },
  }));
}

/**
 * Each hub as a palette result: "NBP" offers "NBP · Prices and curves" (Opportunities) beside the NBP
 * glossary entry, before anything that merely contains the letters. Found by a query only.
 */
export function hubCommands(hubs: readonly string[]): PaletteCommand[] {
  return hubs.map((hub) => ({
    id: `hub.${hub}`,
    group: "navigate" as const,
    kind: "task" as const,
    labelKey: "nav.area.opportunities",
    label: hub,
    subLabelKey: "nav.area.opportunities.prices",
    keywords: [hub],
    consequence: "read" as const,
    placement: actionPlacement("read"),
    findOnly: true,
    target: { mode: "opportunities" as ModeId, modeTask: "prices", page: "market" as WorkspacePageId, view: "curves" },
  }));
}

/**
 * The board's contracts as palette results (review round 3, B10): "Jan-27" opens the contract
 * on the board, "TTF Jan-27" opens its price drawer at that hub. Found by a query only.
 */
export function contractCommands(contracts: ReadonlyArray<{ key: string; label: string }>, hubs: readonly string[]): PaletteCommand[] {
  const target = (contract: string) => ({ mode: "opportunities" as ModeId, modeTask: "board", page: "market" as WorkspacePageId, view: "board", contract });
  return contracts.flatMap((contract) => [
    {
      id: `contract.${contract.key}`,
      group: "navigate" as const,
      kind: "task" as const,
      labelKey: "nav.area.opportunities",
      label: contract.label,
      keywords: [contract.label, contract.label.replace("-", " ")],
      consequence: "read" as const,
      placement: actionPlacement("read"),
      findOnly: true,
      target: target(`${contract.key}:TTF`),
    },
    ...hubs.map((hub) => ({
      id: `contract.${contract.key}.${hub}`,
      group: "navigate" as const,
      kind: "task" as const,
      labelKey: "nav.area.opportunities",
      label: `${hub} ${contract.label}`,
      keywords: [`${hub} ${contract.label}`, `${hub} ${contract.label.replace("-", " ")}`],
      consequence: "read" as const,
      placement: actionPlacement("read"),
      findOnly: true,
      target: target(`${contract.key}:${hub}`),
    })),
  ]);
}

/** Counterparties as palette results (B10): a name opens Book · Limits at that counterparty. */
export function counterpartyCommands(names: readonly string[]): PaletteCommand[] {
  return names.map((name) => ({
    id: `counterparty.${name}`,
    group: "navigate" as const,
    kind: "task" as const,
    labelKey: "nav.area.book",
    label: name,
    subLabelKey: "palette.counterparty",
    keywords: [name],
    consequence: "read" as const,
    placement: actionPlacement("read"),
    findOnly: true,
    target: { mode: "book" as ModeId, modeTask: "limits", page: "contracts" as WorkspacePageId, view: "exposure", counterparty: name },
  }));
}

/**
 * Operations' instruction sheet and capacity panel, and each entry point the timeline names, as
 * palette results (review T5): "instruction sheet" opens the sheet itself, "capacity" or an entry
 * point ("Easington") the capacity panel. Found by a query only.
 */
export function operationsCommands(points: readonly string[]): PaletteCommand[] {
  const target = { mode: "operations" as ModeId, modeTask: "gasday", page: "market" as WorkspacePageId, view: "operations" };
  const base = { group: "navigate" as const, kind: "task" as const, labelKey: "nav.area.operations", consequence: "read" as const, placement: actionPlacement("read"), findOnly: true };
  return [
    { ...base, id: "ops.sheet", subLabelKey: "ops.alias.sheet", aliasKeys: ["ops.alias.sheet", "ops.alias.nomination_sheet"], keywords: ["instruction sheet", "sheet", "nomination sheet"], target: { ...target, ops: "sheet" as const } },
    { ...base, id: "ops.capacity", subLabelKey: "ops.capacity.title_none", aliasKeys: ["ops.alias.capacity"], keywords: ["capacity", "entry capacity", "exit capacity", "booked capacity"], target: { ...target, ops: "capacity" as const } },
    ...[...new Set(points.filter(Boolean))].map((point) => ({
      ...base,
      id: `ops.point.${point}`,
      label: point,
      subLabelKey: "ops.alias.capacity",
      keywords: [point, `${point} entry`, `${point} capacity`],
      target: { ...target, ops: "capacity" as const },
    })),
  ];
}

/** Glossary terms as palette results (#34): "NBP" finds the NBP entry, aliases included. */
export function glossaryCommands(
  terms: ReadonlyArray<{ term: string; aliases?: readonly string[]; definition_zh_cn?: string }>,
): PaletteCommand[] {
  return terms.map((entry) => ({
    id: `glossary.${entry.term}`,
    group: "glossary" as const,
    labelKey: "palette.glossary_term",
    label: entry.term,
    keywords: [...(entry.aliases ?? [])],
    consequence: "read" as const,
    placement: actionPlacement("read"),
    target: { page: "glossary" as WorkspacePageId, term: entry.term },
  }));
}

/**
 * The keyboard shortcut a command has, from the same declaration the key handler reads
 * (`workspaceShortcutCommand`): Ctrl+Shift+1 … 4 are the four modes, 5 Help & Settings and 6
 * Administration (⌘ on a Mac).
 */
export function paletteShortcut(command: PaletteCommand, mac: boolean): string | null {
  const index = (NAVIGATION_SHORTCUT_COMMANDS as readonly string[]).indexOf(command.id);
  if (index < 0) return null;
  return `${mac ? "⌘" : "Ctrl"}+Shift+${index + 1}`;
}

/**
 * The navigation commands: the four modes and each of their tasks, the utility areas and their
 * pages, and the sub-views the URL registry declares. Old names stay findable as aliases.
 */
export function navigationCommands(): PaletteCommand[] {
  const modes: PaletteCommand[] = PRODUCT_MODES.flatMap((mode) => [
    {
      id: `navigate.mode.${mode.id}`,
      group: "navigate" as const,
      kind: "mode" as const,
      labelKey: mode.labelKey,
      aliasKeys: mode.aliasKeys,
      keywords: [mode.id],
      consequence: "read" as const,
      placement: actionPlacement("read"),
      target: { mode: mode.id, page: mode.tasks[0].page, view: mode.tasks[0].pageTask },
    },
    ...mode.tasks.map((task) => ({
      id: `navigate.mode.${mode.id}.${task.id}`,
      group: "navigate" as const,
      kind: "task" as const,
      labelKey: mode.labelKey,
      subLabelKey: task.labelKey,
      aliasKeys: task.aliasKeys,
      keywords: [task.id],
      consequence: "read" as const,
      placement: actionPlacement("read"),
      target: { mode: mode.id, modeTask: task.id, page: task.page, view: task.pageTask },
    })),
  ]);
  // Help & Settings and Administration: utilities, not modes.
  const primaries: PaletteCommand[] = primaryWorkspaces
    .filter((primary) => primary.commercial !== true)
    .map((primary) => ({
      id: `navigate.primary.${primary.id}`,
      group: "navigate",
      labelKey: primary.labelKey,
      consequence: "read",
      placement: actionPlacement("read"),
      target: { primary: primary.id, page: primary.defaultPage },
    }));
  const pages: PaletteCommand[] = workspacePageIds
    .filter((page) => !isModePage(page))
    .map((page) => ({
      id: `navigate.page.${page}`,
      group: "navigate",
      labelKey: `nav.${page}`,
      consequence: "read",
      placement: actionPlacement("read"),
      target: { page },
    }));
  // Every sub-view the URL registry declares that is not itself a mode task, so the palette,
  // links and tabs share one list of destinations (#31). A sub-view of a mode's page (a research
  // dataset view) is listed under the mode. The glossary's single view adds
  // nothing over its page.
  const modeTaskViews = new Set(
    PRODUCT_MODES.flatMap((mode) => mode.tasks.filter((task) => task.pageTask).map((task) => `${task.page}.${task.pageTask}`)),
  );
  const views: PaletteCommand[] = registeredViews()
    .filter((entry) => entry.page !== "glossary" && !modeTaskViews.has(`${entry.page}.${entry.view}`))
    .map((entry) => {
      const mode = PRODUCT_MODES.find((item) => item.tasks.some((task) => task.page === entry.page));
      return {
        id: `navigate.view.${entry.page}.${entry.view}`,
        group: "navigate",
        labelKey: mode ? mode.labelKey : `nav.${entry.page}`,
        subLabelKey: entry.labelKey,
        keywords: [entry.view],
        consequence: "read",
        placement: actionPlacement("read"),
        target: { page: entry.page, view: entry.view, mode: mode?.id },
      };
    });
  return [...modes, ...primaries, ...pages, ...views];
}

/** The translation key of the tag before a result: "Mode", "Task", or the command's group. */
export function paletteTagKey(command: PaletteCommand): string {
  return command.kind ? `experience.palette.kind.${command.kind}` : `experience.palette.group.${command.group}`;
}

/** The text a command is listed under, translated. */
export function paletteLabel(command: PaletteCommand, t: (key: string) => string): string {
  // A named object (a hub) with the task it opens: "NBP · Prices".
  if (command.label) return command.subLabelKey ? `${command.label} · ${t(command.subLabelKey)}` : command.label;
  const main = t(command.labelKey);
  return command.subLabelKey ? `${main} · ${t(command.subLabelKey)}` : main;
}

/** One command per canonical AI action; availability is decided at call time. */
export function aiCommands(): PaletteCommand[] {
  return aiActions.map((contract) => ({
    id: `ai.${contract.action}`,
    group: "ai",
    labelKey: `experience.ai.${contract.action}`,
    consequence: "compute",
    placement: actionPlacement("compute"),
    target: { aiAction: contract.action },
  }));
}

/**
 * Shell utilities. These reuse existing translation keys on purpose: the palette
 * must speak the same vocabulary as the top bar, not introduce synonyms.
 */
export function utilityCommands(): PaletteCommand[] {
  return [
    {
      id: "utility.access-identity",
      group: "utility",
      labelKey: "topbar.access_identity",
      consequence: "read",
      placement: actionPlacement("utility"),
      target: { utility: "access-identity", page: "access" },
    },
    {
      // Desk briefs are drafted from the desk's data for a person to edit and send.
      id: "utility.brief-morning",
      group: "utility",
      labelKey: "brief.morning",
      consequence: "read",
      placement: actionPlacement("utility"),
      target: { utility: "brief-morning" },
    },
    {
      id: "utility.brief-eod",
      group: "utility",
      labelKey: "brief.eod",
      consequence: "read",
      placement: actionPlacement("utility"),
      target: { utility: "brief-eod" },
    },
    {
      // The answer bar is the product's help entry: "help", "manual", "report a problem" and
      // "bug" find these, as the account menu offers them (no help button on the bar).
      id: "utility.help",
      group: "utility",
      labelKey: "topbar.open_help",
      aliasKeys: ["topbar.keyboard_shortcuts", "palette.alias.help"],
      consequence: "read",
      placement: actionPlacement("utility"),
      target: { utility: "help" },
    },
    {
      // Workstation windows (pure Web / PWA): the command runs from the Enter key or a click, a
      // user gesture, so the browser lets the new window open (app/host/workstationActions.ts).
      id: "utility.pop-out",
      group: "utility",
      labelKey: "palette.pop_out_workspace",
      aliasKeys: ["topbar.pop_out"],
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "pop-out" },
    },
    {
      id: "utility.multi-monitor-layout",
      group: "utility",
      labelKey: "palette.multi_monitor_layout",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "multi-monitor-layout" },
    },
    {
      id: "utility.link-channel-1",
      group: "utility",
      labelKey: "palette.link_channel_1",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "link-channel-1" },
    },
    {
      id: "utility.link-channel-2",
      group: "utility",
      labelKey: "palette.link_channel_2",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "link-channel-2" },
    },
    {
      id: "utility.link-channel-3",
      group: "utility",
      labelKey: "palette.link_channel_3",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "link-channel-3" },
    },
    {
      id: "utility.link-channel-4",
      group: "utility",
      labelKey: "palette.link_channel_4",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "link-channel-4" },
    },
    {
      id: "utility.unlink-window",
      group: "utility",
      labelKey: "palette.unlink_window",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "unlink-window" },
    },
    {
      // Reading size is per window (app/model/readingSize.ts): Large for a screen read at a glance.
      id: "utility.reading-large",
      group: "utility",
      labelKey: "palette.reading_large",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "reading-large" },
    },
    {
      id: "utility.reading-standard",
      group: "utility",
      labelKey: "palette.reading_standard",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "reading-standard" },
    },
    {
      // Panels of the Opportunities screen can be moved, resized, hidden and added back
      // (components/workspace/PanelGrid.tsx); the palette opens the screen in arrange mode.
      id: "utility.arrange-panels",
      group: "utility",
      labelKey: "palette.arrange_panels",
      keywords: ["layout", "customise", "customize", "move", "resize", "hide", "panel", "workspace"],
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "arrange-panels" },
    },
    {
      id: "utility.report-problem",
      group: "utility",
      labelKey: "topbar.report_problem",
      aliasKeys: ["support.title", "palette.alias.report_problem"],
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "report-problem" },
    },
    {
      id: "utility.sign-out",
      group: "utility",
      labelKey: "topbar.sign_out",
      consequence: "utility",
      placement: actionPlacement("utility"),
      target: { utility: "sign-out" },
    },
  ];
}

export function buildPaletteCommands(): PaletteCommand[] {
  return [...navigationCommands(), ...aiCommands(), ...utilityCommands()];
}

/**
 * Inspector commands for the objects the Active Context currently holds. Object
 * detail belongs in the canonical Inspector (V2 04 section 6), so the palette is
 * the one entry point that does not require redesigning a surface first.
 */
export function inspectionCommands(
  context: {
    routeId?: string | null;
    resourceId?: string | null;
  },
  originPage: WorkspacePageId,
): PaletteCommand[] {
  const candidates: Array<[InspectorSubjectKind, string | null | undefined]> = [
    ["route", context.routeId],
    ["resource", context.resourceId],
  ];
  return candidates
    .filter(([, ref]) => Boolean(ref))
    .map(([kind]) => ({
      id: `inspect.${kind}`,
      group: "inspect" as const,
      labelKey: `experience.inspect.${kind}`,
      consequence: "read" as const,
      placement: detailPlacement(),
      target: { inspector: kind, page: originPage },
    }));
}

/** What the client knows when deciding whether a command may be offered. */
export interface PaletteAvailability {
  /** Capability names from the ExperienceProfile composition. */
  readonly capabilities: readonly string[];
  /** Whether the Active Context carries the identifiers a command needs. */
  readonly activeContextComplete: boolean;
  /**
   * Evidence references the Active Context holds, when the caller can supply them.
   * Wave 7 added this additively: an AI command is then gated by the same rule the
   * Copilot surface applies (`aiActionIsAvailable`), so a command is never offered
   * while the action it would invoke is withheld. Callers that do not pass it keep
   * the previous behaviour, where the AI gate is capability plus context.
   */
  readonly evidenceRefCount?: number;
}

const AI_ACTION_CAPABILITY: Readonly<Record<AiActionKind, string>> = {
  ask: "research.query",
  explain: "research.query",
  compare: "research.query",
  challenge: "research.query",
  draft: "analysis.query",
};

/**
 * Whether a command may be offered. Unavailability is shown, never hidden
 * silently: the palette explains what is missing. This is presentation - the
 * backend still authorises the corresponding request.
 */
export function paletteCommandAvailable(
  command: PaletteCommand,
  availability: PaletteAvailability,
): boolean {
  if (command.group === "navigate" && command.target.page === "access") {
    return (
      ADMINISTRATION_CAPABILITIES.some((capability) => availability.capabilities.includes(capability)) ||
      availability.capabilities.includes("audit.read")
    );
  }
  if (command.group === "navigate" && (command.target.primary === "administration" || ["sources", "runtime"].includes(command.target.page ?? ""))) {
    return ADMINISTRATION_CAPABILITIES.some((capability) => availability.capabilities.includes(capability));
  }
  if (command.target.aiAction) {
    const capability = AI_ACTION_CAPABILITY[command.target.aiAction];
    if (!availability.capabilities.includes(capability)) return false;
    if (availability.evidenceRefCount === undefined) return availability.activeContextComplete;
    return aiActionIsAvailable(command.target.aiAction, {
      activeContextComplete: availability.activeContextComplete,
      evidenceRefCount: availability.evidenceRefCount,
    });
  }
  if (command.target.utility === "access-identity") {
    return availability.capabilities.includes("access.manage") || availability.capabilities.includes("audit.read");
  }
  if (command.target.utility === "arrange-panels") {
    // Only whoever can open the Opportunities board has panels to arrange (its task needs market.read).
    return availability.capabilities.includes("market.read");
  }
  if (command.target.utility === "brief-morning" || command.target.utility === "brief-eod") {
    return availability.capabilities.includes("portfolio.read");
  }
  return true;
}

/** Reason key explaining why a command is unavailable (empty when it is available). */
export function paletteUnavailableReasonKey(
  command: PaletteCommand,
  availability: PaletteAvailability,
): string | null {
  if (paletteCommandAvailable(command, availability)) return null;
  if (command.target.aiAction) {
    if (!availability.capabilities.includes(AI_ACTION_CAPABILITY[command.target.aiAction])) {
      return "experience.palette.unavailable_capability";
    }
    if (!availability.activeContextComplete) return "experience.palette.unavailable_context";
    return "experience.palette.unavailable_evidence";
  }
  return "experience.palette.unavailable_capability";
}

/**
 * A command the person's role can never run is left out of the palette rather than listed
 * greyed out: a trader has no use for an administrator's page or an AI action the
 * organisation has not granted. A command that is only waiting on context (nothing selected
 * yet) stays, with its reason, because the person can make it available.
 */
export function paletteCommandHidden(command: PaletteCommand, availability: PaletteAvailability): boolean {
  return paletteUnavailableReasonKey(command, availability) === "experience.palette.unavailable_capability";
}

export const DEFAULT_PALETTE_LIMIT = 8;

/**
 * Rank matches for a query: label prefix first, then substring, then the rest.
 * The caller supplies `labelFor` so this module stays independent of i18n and of the
 * React tree, and so tests can rank with fixture labels.
 */
export function filterPaletteCommands(
  commands: readonly PaletteCommand[],
  query: string,
  labelFor: (command: PaletteCommand) => string,
  limit: number = DEFAULT_PALETTE_LIMIT,
  /** Earlier names of a command, translated (old area and task names, in either language). */
  aliasesFor: (command: PaletteCommand) => readonly string[] = () => [],
): PaletteCommand[] {
  // One row per destination and label: a primary and the page it opens under the same
  // name ("Market" and "Market") are one result (#34).
  const seen = new Set<string>();
  const unique = commands.filter((command) => {
    const key = `${labelFor(command).toLowerCase()}|${command.target.page ?? command.id}|${command.target.view ?? ""}|${command.target.term ?? ""}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const needle = query.trim().toLowerCase();
  if (!needle) return unique.filter((command) => command.group !== "glossary" && !command.findOnly).slice(0, limit);
  const prefix: PaletteCommand[] = [];
  const contains: PaletteCommand[] = [];
  for (const command of unique) {
    const label = labelFor(command).toLowerCase();
    const keywords = [...(command.keywords ?? []), ...aliasesFor(command)].map((word) => word.toLowerCase());
    if (label.startsWith(needle) || keywords.some((word) => word.startsWith(needle))) prefix.push(command);
    else if (
      label.includes(needle) ||
      keywords.some((word) => word.includes(needle)) ||
      // "runtime deliv" finds "Runtime · Delivery": every word appears somewhere.
      (needle.includes(" ") && needle.split(/\s+/).every((part) => label.includes(part))) ||
      (command.group !== "glossary" && command.id.toLowerCase().includes(needle))
    ) {
      contains.push(command);
    }
  }
  return [...prefix, ...contains].slice(0, limit);
}

/**
 * 0 when a command is exactly what was typed (its name, the name before " · ", a keyword or an
 * alias): "NBP" puts the NBP glossary entry and NBP · Prices above everything that merely
 * starts with or contains the letters, whatever their group. 1 otherwise.
 */
export function paletteMatchRank(
  command: PaletteCommand,
  query: string,
  labelFor: (command: PaletteCommand) => string,
  aliasesFor: (command: PaletteCommand) => readonly string[] = () => [],
): 0 | 1 {
  const needle = query.trim().toLowerCase();
  if (!needle) return 1;
  const label = labelFor(command).toLowerCase();
  if (label === needle || label.split(" · ")[0] === needle) return 0;
  return [...(command.keywords ?? []), ...aliasesFor(command)].some((word) => word.toLowerCase() === needle) ? 0 : 1;
}

/**
 * The results in the order the palette lists them: exact matches first, then by group in
 * `groupOrder` (stable, so the filter's prefix-then-contains order holds within each).
 */
export function orderPaletteResults(
  filtered: readonly PaletteCommand[],
  query: string,
  labelFor: (command: PaletteCommand) => string,
  groupOrder: readonly string[],
  aliasesFor: (command: PaletteCommand) => readonly string[] = () => [],
): PaletteCommand[] {
  const rank = new Map(filtered.map((command) => [command, paletteMatchRank(command, query, labelFor, aliasesFor)]));
  return [...filtered].sort((left, right) =>
    (rank.get(left) ?? 1) - (rank.get(right) ?? 1) || groupOrder.indexOf(left.group) - groupOrder.indexOf(right.group));
}

export interface PaletteKeyEvent {
  readonly key: string;
  readonly ctrlKey?: boolean;
  readonly metaKey?: boolean;
  readonly altKey?: boolean;
  readonly shiftKey?: boolean;
  readonly code?: string;
  readonly isComposing?: boolean;
  readonly repeat?: boolean;
}

/** Ctrl+K (Windows/Linux) or Cmd+K (macOS): one palette shortcut, no chords. */
export function isPaletteShortcut(event: PaletteKeyEvent): boolean {
  const modified = Boolean(event.ctrlKey) || Boolean(event.metaKey);
  return !event.isComposing && !event.repeat && modified && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k";
}

export function isPaletteDismissKey(event: PaletteKeyEvent): boolean {
  return event.key === "Escape";
}

export function commandById(id: string): PaletteCommand | undefined {
  return buildPaletteCommands().find((command) => command.id === id);
}

/**
 * Command ids from before the three areas, still sent by desktop shells whose menu predates them
 * (and by the menus of the four-mode shell): each runs the area or page it became (Market and
 * Desk → Opportunities, Decision Center and Deals → Opportunities · All, Strategy and Research →
 * Analysis, Portfolio → Book).
 */
export const LEGACY_COMMAND_IDS: Readonly<Record<string, string>> = {
  "navigate.primary.market": "navigate.mode.opportunities",
  "navigate.primary.portfolio": "navigate.mode.book",
  "navigate.primary.strategy": "navigate.mode.analysis",
  "navigate.primary.decision": "navigate.mode.opportunities.all",
  "navigate.mode.desk": "navigate.mode.opportunities",
  "navigate.mode.deals": "navigate.mode.opportunities.all",
  "navigate.mode.research": "navigate.mode.analysis",
};

export function currentCommandId(id: string): string {
  return LEGACY_COMMAND_IDS[id] ?? id;
}

/** Physical number keys work across keyboard layouts; never navigate while editing. */
export function workspaceShortcutCommand(event: PaletteKeyEvent, editing: boolean): string | null {
  if (editing || event.isComposing || event.repeat || event.altKey || !event.shiftKey ||
      !(event.ctrlKey || event.metaKey)) return null;
  const digit = /^(?:Digit)?([1-6])$/.exec(event.code ?? event.key)?.[1];
  return digit ? NAVIGATION_SHORTCUT_COMMANDS[Number(digit) - 1] ?? null : null;
}

/** Where focus means typing: a field, an editable region, or inside an open layer. */
export const EDITING_FOCUS_SELECTOR =
  "input, textarea, select, [contenteditable]:not([contenteditable=false]), dialog, [role=dialog], [role=alertdialog], [role=menu], [role=listbox], [role=combobox]";

/**
 * An open layer anywhere on the page: a native dialog or sheet (`<dialog open>`), a modal, an open
 * menu or listbox. While one is open a bare key belongs to it, wherever focus happens to be.
 */
export const OPEN_LAYER_SELECTOR =
  "dialog[open], [aria-modal=true], [role=dialog]:not([hidden]), [role=alertdialog]:not([hidden]), [role=menu]:not([hidden]), [role=listbox]:not([hidden])";

interface ClosestTarget { closest(selector: string): unknown }
interface LayerRoot { querySelector(selector: string): unknown }

/**
 * Whether the keyboard is the user's typing rather than a command: focus in a field or inside a
 * layer (review item 1: the dialogs are native `<dialog>` elements, not `[role=dialog]`), or any
 * layer open on the page.
 */
export function shortcutsSuspended(active: ClosestTarget | null | undefined, root: LayerRoot | null | undefined): boolean {
  if (active && typeof active.closest === "function" && active.closest(EDITING_FOCUS_SELECTOR)) return true;
  return Boolean(root?.querySelector(OPEN_LAYER_SELECTOR));
}

/** How long after G the second key of a two-key move is read. */
export const GO_TO_WINDOW_MS = 1500;

/**
 * The design's bare keys: 1, 2 and 3 open Opportunities, Operations and Book; G then C, A, S or
 * H opens Contracts, Analysis, Settings or Help. Never while editing, never with a modifier, and
 * never on a repeat. `pendingG` is when G was pressed (null if not), so a test pins the clock.
 */
export function bareShortcutCommand(
  event: PaletteKeyEvent,
  editing: boolean,
  pendingG: number | null,
  nowMs: number,
): { commandId: string | null; pendingG: number | null } {
  if (editing || event.isComposing || event.repeat || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
    return { commandId: null, pendingG: null };
  }
  const key = event.key.toLowerCase();
  if (pendingG !== null && nowMs - pendingG <= GO_TO_WINDOW_MS) {
    const commandId = GO_TO_SHORTCUTS[key] ?? null;
    if (commandId) return { commandId, pendingG: null };
  }
  if (key === "g") return { commandId: null, pendingG: nowMs };
  const digit = /^(?:Digit)?([1-3])$/.exec(event.code ?? event.key)?.[1];
  return { commandId: digit ? NAVIGATION_SHORTCUT_COMMANDS[Number(digit) - 1] : null, pendingG: null };
}
