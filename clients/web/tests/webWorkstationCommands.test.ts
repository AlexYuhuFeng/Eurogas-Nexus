/**
 * The web workstation commands (the pure Web / PWA replacement of the retired desktop menu):
 * pop out the current workspace, open the multi-monitor desk layout, pin / unpin window context
 * sync. Each is a Command Palette command the shell can run, translated in both languages, and
 * the linked-window sync is wired through the trader context owner without an echo path.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { commandById, utilityCommands } from "../src/app/experience/commandPalette.ts";
import { MULTI_MONITOR_PROFILE, linkWindowToChannel } from "../src/app/host/workstationActions.ts";
import { getWindowChannel, resetWindowChannelState } from "../src/app/host/multiWindow.ts";
import { workstationProfile } from "../src/app/host/workstation.ts";

const web = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf8");
const en = JSON.parse(web("i18n/en.json")) as Record<string, string>;
const zh = JSON.parse(web("i18n/zh.json")) as Record<string, string>;

const WINDOW_COMMANDS = [
  ["utility.pop-out", "pop-out", "palette.pop_out_workspace"],
  ["utility.multi-monitor-layout", "multi-monitor-layout", "palette.multi_monitor_layout"],
  ["utility.link-channel-1", "link-channel-1", "palette.link_channel_1"],
  ["utility.link-channel-2", "link-channel-2", "palette.link_channel_2"],
  ["utility.link-channel-3", "link-channel-3", "palette.link_channel_3"],
  ["utility.link-channel-4", "link-channel-4", "palette.link_channel_4"],
  ["utility.unlink-window", "unlink-window", "palette.unlink_window"],
] as const;

test("the window commands are palette commands the shell handles", () => {
  const shell = web("app/shell/AppShell.tsx");
  for (const [id, utility, labelKey] of WINDOW_COMMANDS) {
    const command = commandById(id);
    assert.ok(command, `${id} is a palette command`);
    assert.equal(command.group, "utility");
    assert.equal(command.target.utility, utility);
    assert.equal(command.labelKey, labelKey);
    assert.ok(utilityCommands().some((item) => item.id === id));
    // The shell runs it from the palette's gesture (Enter or a click), so window.open is allowed.
    // The four channel commands share one handler keyed by the "link-channel-" prefix.
    const handled = utility.startsWith("link-channel-") ? 'utility.startsWith\\("link-channel-"\\)' : `utility === "${utility}"`;
    assert.match(shell, new RegExp(handled), `${utility} is handled by the shell`);
  }
  assert.match(shell, /popOutWorkspace\(navigation\.activeWorkspace\)/);
  assert.match(shell, /openMultiMonitorLayout\(\)/);
  assert.match(shell, /linkWindowToChannel\(/);
});

test("every string the window controls can show exists in both languages", () => {
  const keys = [
    ...WINDOW_COMMANDS.map(([, , labelKey]) => labelKey),
    "topbar.pop_out",
    "topbar.pop_out_title",
    "topbar.window_channel",
    "topbar.window_link_word",
    "topbar.window_unlinked",
    "topbar.window_link_menu",
    "topbar.window_link_aria",
    "topbar.window_link_title",
    "window.popup_blocked",
    "window.pop_out_unavailable",
    "window.layout_opened",
    "window.layout_partial",
    "window.channel_notice",
    "window.unlinked_notice",
    "pwa.update_available",
    "pwa.update_reload",
  ];
  for (const key of keys) {
    assert.ok(en[key], `en is missing ${key}`);
    assert.ok(zh[key], `zh is missing ${key}`);
    assert.notEqual(en[key], zh[key], `${key} is not translated`);
    assert.match(zh[key], /[一-鿿]/, `${key} has no Chinese text`);
  }
  // Every message key the actions can answer with is a real translation key.
  const actions = web("app/host/workstationActions.ts");
  for (const match of actions.matchAll(/key: "([a-z_.]+)"/g)) assert.ok(en[match[1]], match[1]);
});

test("linking a window to a channel or to none says what the window now does", () => {
  resetWindowChannelState();
  const globals = globalThis as Record<string, unknown>;
  const original = globals.window;
  delete globals.window; // no tab storage: the channel lives in memory only
  try {
    assert.equal(getWindowChannel(), "1", "a new window is on channel 1");
    assert.deepEqual(linkWindowToChannel("3"), { key: "window.channel_notice", options: { channel: "3" } });
    assert.equal(getWindowChannel(), "3");
    assert.deepEqual(linkWindowToChannel("none"), { key: "window.unlinked_notice" });
    assert.equal(getWindowChannel(), "none");
    assert.deepEqual(linkWindowToChannel("1"), { key: "window.channel_notice", options: { channel: "1" } });
  } finally {
    if (original !== undefined) globals.window = original;
    resetWindowChannelState();
  }
});

test("the multi-monitor layout is the market board with the network map, not a new surface", () => {
  const profile = workstationProfile(MULTI_MONITOR_PROFILE);
  assert.deepEqual(
    profile.windows.map((window) => [window.role, window.page, window.task]),
    [
      ["primary", "market", "overview"],
      ["supporting", "market", "network"],
    ],
  );
});

test("the top bar gets one additive control, and the trader context owner wires the sync", () => {
  const topBar = web("components/WorkspaceTopBar.tsx");
  assert.match(topBar, /import \{ WindowLinkControls \} from "\.\/WindowLinkControls";/);
  assert.equal((topBar.match(/<WindowLinkControls /g) ?? []).length, 1);

  const controls = web("components/WindowLinkControls.tsx");
  assert.match(controls, /popOutWorkspace\(activeWorkspace\)/);
  assert.match(controls, /data-window-link=\{channel\}/);
  assert.match(controls, /data-window-pop-out/);
  assert.match(controls, /import \{ Popover \} from "@\/components\/ui\/Popover"/, "the chip reuses the Popover primitive");
  assert.match(web("components/PanelWindowHeader.tsx"), /<WindowChannelChip /);

  const trader = web("app/context/useTraderContext.ts");
  assert.match(trader, /subscribeContextSync\(/);
  // Only the user-facing setters send; a received context goes straight to setContext, so a window
  // cannot re-broadcast what it was told (and the channel drops its own messages as well).
  const received = /const applyMessage = useCallback\(\(message: ContextSyncMessage\) => \{[\s\S]*?\n  \}, \[\]\);/.exec(trader)?.[0] ?? "";
  assert.notEqual(received, "", "the receive function must exist");
  assert.match(trader, /subscribeContextSync\(applyMessage\)/);
  // A joining window adopts the remembered context through the same function, never a sender.
  assert.match(trader, /applyMessage\(remembered\)/);
  assert.doesNotMatch(received, /sendContext|broadcastContextSync|setGasDay|setHubId|setDeliveryProduct/);
  assert.match(received, /isIdentityGateOpen\(useApiStore\.getState\(\)\.authState\)/);
  for (const sender of ["gasDay", "deliveryProduct", "hubId"]) {
    assert.match(trader, new RegExp(`sendContext\\(\\{ ${sender}`), `${sender} is sent when set`);
  }
  assert.match(trader, /useDeskSelection\.subscribe\(/);
  assert.match(trader, /applyingRemoteContract/);
});

test("nothing in the workstation uses the browser full-screen mode", () => {
  for (const file of ["app/host/multiWindow.ts", "app/host/workstationActions.ts", "components/WindowLinkControls.tsx"]) {
    assert.doesNotMatch(web(file), /requestFullscreen|webkitRequestFullscreen|fullscreenElement|exitFullscreen/, file);
  }
});
