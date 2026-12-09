import assert from "node:assert/strict";
import test from "node:test";

import type { PositionLadderRowDTO } from "../src/api/client.ts";
import {
  barShare,
  cargoTitle,
  groupLadderByMonth,
  ladderMonthLabel,
  overallHedgeRatio,
} from "../src/app/model/positionLadderModel.ts";

const rows: PositionLadderRowDTO[] = [
  { hub: "TTF", month: "2026-12", physical_mwh: 310_000, financial_mwh: 0, net_mwh: 310_000, hedge_ratio: 0 },
  { hub: "NBP", month: "2026-12", physical_mwh: -62_000, financial_mwh: 0, net_mwh: -62_000, hedge_ratio: 0 },
  { hub: "TTF", month: "2026-11", physical_mwh: 300_000, financial_mwh: -180_000, net_mwh: 120_000, hedge_ratio: 0.6 },
];

test("months come in delivery order with their net", () => {
  const months = groupLadderByMonth(rows);
  assert.deepEqual(months.map((m) => [m.month, m.net_mwh]), [["2026-11", 120_000], ["2026-12", 248_000]]);
  assert.equal(ladderMonthLabel("2026-11"), "Nov-26");
});

test("hedge ratio and bar widths", () => {
  assert.equal(overallHedgeRatio({ totals: { physical_mwh: 548_000, financial_mwh: -180_000 } }), 180_000 / 548_000);
  assert.equal(overallHedgeRatio({ totals: { physical_mwh: 0, financial_mwh: 10 } }), null);
  assert.equal(barShare(310_000, rows), 1);
  assert.equal(barShare(-62_000, rows), 0.2);
});

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

test("a row names the cargoes behind it by cargo id", () => {
  const t = (key: string, options?: Record<string, unknown>) =>
    `${key}:${options?.cargo}:${options?.physical}:${options?.financial}`;
  const format = (value: number) => String(Math.round(value));
  assert.equal(cargoTitle({ cargoes: [] }, t, format), undefined);
  assert.equal(cargoTitle({}, t, format), undefined);
  assert.equal(
    cargoTitle(
      {
        cargoes: [
          { cargo_id: "SAB-0420", physical_mwh: 744_000.4, financial_mwh: -500_000 },
          { cargo_id: "CAM-0301", physical_mwh: 0, financial_mwh: -1_000_000 },
        ],
      },
      t,
      format,
    ),
    "position.cargo_line:SAB-0420:744000:-500000\nposition.cargo_line:CAM-0301:0:-1000000",
  );
});

test("PositionLadderPanel displays NBP mark unit as p/th rather than GBp/th", async () => {
  const t = (key: string) => key;
  try {
    const harness = await loadApiStore();
    const { PositionLadderPanel } = await harness.load<typeof import("../src/components/PositionLadderPanel.tsx")>(
      "/src/components/PositionLadderPanel.tsx",
    );
    const { readFileSync } = await import("node:fs");
    const source = readFileSync(new URL("../src/components/PositionLadderPanel.tsx", import.meta.url), "utf8");
    assert.match(source, /unitLabel\(row\.mark_quote_unit!\)/);

    const html = renderToStaticMarkup(React.createElement(PositionLadderPanel, { t }));
    assert.equal(html.includes("GBp/th"), false);
  } finally {
    await closeApiStoreHarness();
  }
});
