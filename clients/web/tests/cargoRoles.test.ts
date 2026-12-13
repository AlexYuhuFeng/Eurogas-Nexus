/**
 * LNG-2: a cargo change reaches each role. The plan sheet shows each role's message (the reader's
 * own first, withdrawn ones struck through with the reason, in the reader's language); the
 * board shows who must act and what the ETA rests on (lesson P3).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { CargoEtaDTO, CargoPlanBoardLineDTO, CargoRoleMessageDTO } from "../src/api/client.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

const h = React.createElement;
const render = (element: React.ReactElement) => renderToStaticMarkup(element);
const t = (key: string, options?: Record<string, unknown>) =>
  options && Object.keys(options).length ? `${key}(${Object.entries(options).map(([k, v]) => `${k}=${String(v)}`).join(",")})` : key;

const ETA: CargoEtaDTO = {
  basis: "ais_declared",
  confidence: "low",
  source: "KPLER",
  recorded_at_utc: "2026-11-24T09:00:00+00:00",
  text: "ETA from KPLER (the ETA declared in AIS, low confidence)",
};

function message(role: CargoRoleMessageDTO["role"], extra: Partial<CargoRoleMessageDTO> = {}): CargoRoleMessageDTO {
  return {
    alert_id: `a-${role}`,
    cargo_id: "SAB-0420",
    role,
    category: `lng_${role}`,
    for: [],
    status: "open",
    severity: "warning",
    title: `${role} title`,
    title_zh: `${role} 标题`,
    lines: [`${role} line`],
    lines_zh: [`${role} 行`],
    items: [],
    due_utc: "2026-11-28T00:00:00+00:00",
    inputs_as_of: { eta: ETA, revision: 2, event_at_utc: "2026-11-24T09:00:00+00:00", rebuilt_at_utc: "2026-11-24T09:00:01+00:00", line: "Inputs: ..." },
    withdrawn: null,
    notified_at_utc: "2026-11-24T09:00:01+00:00",
    updated_at_utc: "2026-11-24T09:00:01+00:00",
    simulated: false,
    mine: false,
    ...extra,
  };
}

test("Plan sheet: each role's message, the reader's first, withdrawn ones with their reason", async () => {
  const { load } = await loadApiStore();
  const { RoleMessages } = await load<typeof import("../src/components/CargoPlanView.tsx")>("/src/components/CargoPlanView.tsx");
  const roles = [
    message("desk_head", { status: "withdrawn", withdrawn: { reason: "the change is no longer material", reason_zh: "变化已不再重大", at_utc: "2026-11-24T09:30:00+00:00", revision: 3 } }),
    message("risk", { severity: "critical" }),
    message("trader", { mine: true }),
  ];
  const html = render(h(RoleMessages, { roles, t, language: "en" }));
  const order = [...html.matchAll(/data-role="([a-z_]+)"/g)].map((match) => match[1]);
  assert.deepEqual(order, ["trader", "risk", "desk_head"]);
  assert.match(html, /data-role="risk" data-severity="critical" data-status="open"/);
  assert.match(html, /lng\.cargo\.role_mine/);
  assert.match(html, /trader line/);
  assert.match(html, /data-status="withdrawn"/);
  assert.match(html, /lng\.cargo\.roles\.withdrawn_because\(reason=the change is no longer material\)/);
  assert.doesNotMatch(html, /desk_head line/); // a withdrawn message is not acted on
  assert.match(html, /lng\.cargo\.roles\.revision\(revision=2\)/);
  const zh = render(h(RoleMessages, { roles, t, language: "zh-CN" }));
  assert.match(zh, /trader 标题/);
  assert.match(zh, /trader 行/);
  assert.match(zh, /reason=变化已不再重大/);
  assert.match(render(h(RoleMessages, { roles: [], t, language: "en" })), /lng\.cargo\.roles\.none/);
});

test("Board: who must act, the reader's role marked, and what the ETA rests on", async () => {
  const { load } = await loadApiStore();
  const { RoleChips } = await load<typeof import("../src/components/CargoBoard.tsx")>("/src/components/CargoBoard.tsx");
  const { EtaBasis } = await load<typeof import("../src/components/CargoPlanView.tsx")>("/src/components/CargoPlanView.tsx");
  const line = {
    cargo_id: "SAB-0420",
    attention: [
      { alert_id: "a-trader", role: "trader", severity: "critical", title: "t", title_zh: null, due_utc: null, mine: true, updated_at_utc: "2026-11-24T09:00:01+00:00" },
      { alert_id: "a-risk", role: "risk", severity: "warning", title: "r", title_zh: null, due_utc: null, mine: false, updated_at_utc: "2026-11-24T09:00:01+00:00" },
    ],
  } as CargoPlanBoardLineDTO;
  const chips = render(h(RoleChips, { line, t, language: "en" }));
  assert.match(chips, /data-mine="true" data-role="trader"><span[^>]*data-tone="breach"[^>]*>(<svg[\s\S]*?<\/svg>)?lng\.cargo\.role\.trader · lng\.cargo\.role_mine/);
  assert.match(chips, /data-mine="false" data-role="risk"><span[^>]*data-tone="watch"/);
  assert.match(render(h(RoleChips, { line: { cargo_id: "x" } as CargoPlanBoardLineDTO, t, language: "en" })), />–</);
  const basis = render(h(EtaBasis, { eta: ETA, t }));
  assert.match(basis, /data-confidence="low"/);
  assert.match(basis, /lng\.cargo\.eta_basis\.ais_declared · lng\.cargo\.eta_confidence\.low/);
  assert.match(render(h(EtaBasis, { eta: { ...ETA, basis: null, confidence: null }, t })), /eta_basis\.none · lng\.cargo\.eta_confidence\.none/);
});

test("Every new string has English and Chinese, and channels can subscribe to both new categories", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
  const keys = [
    "lng.cargo.col.attention",
    "notify.category_cargo", "notify.category_desk_head", "lng.cargo.roles.title", "lng.cargo.role_mine",
    ...["trader", "scheduler", "risk", "desk_head"].map((role) => `lng.cargo.role.${role}`),
    ...["master_notice", "ais_declared", "feed_estimate", "schedule", "manual", "none"].map((basis) => `lng.cargo.eta_basis.${basis}`),
    ...["high", "medium", "low", "none"].map((confidence) => `lng.cargo.eta_confidence.${confidence}`),
  ];
  for (const key of keys) {
    assert.ok(en[key], `en ${key}`);
    assert.ok(zh[key] && zh[key] !== en[key], `zh ${key}`);
  }
  const panel = readFileSync(new URL("../src/components/NotificationChannelsPanel.tsx", import.meta.url), "utf8");
  assert.match(panel, /"cargo"/);
  assert.match(panel, /"desk_head"/);
});
