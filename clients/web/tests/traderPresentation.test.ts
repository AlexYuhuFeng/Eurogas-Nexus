/**
 * Trader-first presentation rules that a test can hold (AGENTS rules 17 and 19):
 * (a) every instant the shared formatter renders names its zone;
 * (b) a simulated figure carries the simulated mark beside the value, never only in a banner;
 * (c) units: the GB hub (NBP) in pence per therm and therms per day, the continent in EUR/MWh
 *     and MW, and every unit selector in the client says the same.
 */
import assert from "node:assert/strict";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { hubQuoteUnit } from "../src/app/contractChoices.ts";
import { EUROPEAN_GAS_HUBS } from "../src/app/masterData/hubs.ts";
import { quoteUnit } from "../src/app/model/priceCharts.ts";
import { hubPositionUnit, hubPriceUnit } from "../src/app/model/traderBoardModel.ts";
import { formatInstant, TIME_ZONE_PREFERENCES } from "../src/app/time/timeFormat.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

test("(a) every instant the formatter renders ends with its zone", () => {
  const now = Date.parse("2026-12-05T10:00:00Z");
  const instants = ["2026-12-05T09:15:00Z", "2026-12-04T23:59:59Z", "2025-07-01T05:00:00Z", now];
  for (const language of ["en", "zh-CN"]) {
    for (const preference of TIME_ZONE_PREFERENCES) {
      for (const deviceZone of ["Europe/London", "Asia/Shanghai", "America/New_York"]) {
        for (const date of ["auto", "always", "never"] as const) {
          for (const seconds of [false, true]) {
            for (const value of instants) {
              const shown = formatInstant(value, { language, preference, deviceZone, nowMs: now, date, seconds });
              assert.ok(shown, String(value));
              assert.ok(shown.zone.length > 0, "a zone name");
              assert.ok(
                shown.text.endsWith(` ${shown.zone}`),
                `"${shown.text}" (${language}, ${preference}, ${deviceZone}) does not name its zone`,
              );
              assert.ok(shown.title.includes("UTC"), "the tooltip carries the UTC instant");
            }
          }
        }
      }
    }
  }
});

test("(b) a simulated key figure carries the simulated mark beside the value", async () => {
  const { load } = await loadApiStore();
  const { KeyFigure } = await load<typeof import("../src/components/ui/index.ts")>("/src/components/ui/index.ts");
  const html = renderToStaticMarkup(React.createElement(KeyFigure, { label: "TTF M1", value: "31.250", unit: "EUR/MWh", state: "simulated" }));
  const inValue = (markup: string) => /<strong[^>]*>([\s\S]*?)<\/strong>/.exec(markup)?.[1] ?? "";
  assert.match(inValue(html), /data-state="simulated"/, "the mark sits beside the value, not only in the age line");
  const current = renderToStaticMarkup(React.createElement(KeyFigure, { label: "TTF M1", value: "31.250", unit: "EUR/MWh" }));
  assert.doesNotMatch(current, /data-state="simulated"/);
  const own = renderToStaticMarkup(
    React.createElement(KeyFigure, {
      label: "TTF M1",
      value: "31.250",
      state: "simulated",
      marker: React.createElement("span", { className: "ds-cell-mark", "data-state": "simulated" }, "SIM"),
    }),
  );
  assert.equal(inValue(own).match(/data-state="simulated"/g)?.length, 1, "a marker the caller passes is not doubled");
});

test("(c) GB in pence per therm and therms, the continent in EUR/MWh and MW, in every selector", () => {
  for (const hub of EUROPEAN_GAS_HUBS) {
    const gb = hub === "NBP";
    assert.equal(hubPriceUnit(hub), gb ? "p/th" : "EUR/MWh", hub);
    assert.equal(quoteUnit(hub), gb ? "GBp/th" : "EUR/MWh", hub);
    assert.equal(hubQuoteUnit(hub), gb ? "GBp/th" : "EUR/MWh", hub);
    assert.equal(hubPositionUnit(hub), gb ? "th/d" : "MW", hub);
    assert.equal(hubPriceUnit(hub.toLowerCase()), hubPriceUnit(hub), "case does not change the unit");
  }
});
