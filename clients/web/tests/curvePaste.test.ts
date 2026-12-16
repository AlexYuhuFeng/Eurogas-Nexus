import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { extractHubPrices, parsePastedCurve } from "../src/app/model/curvePaste.ts";

test("parses Excel tab-separated Period and Price rows and skips header + blank lines", () => {
  const raw = [
    "",
    "Period\tPrice",
    "2026-11\t34.50",
    "2026-12\t36.20",
    "",
    "2027-01\t38.05",
  ].join("\r\n");

  const result = parsePastedCurve(raw, 24);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.periods, [
    { periodId: "2026-11", marketPrice: "34.50" },
    { periodId: "2026-12", marketPrice: "36.20" },
    { periodId: "2027-01", marketPrice: "38.05" },
  ]);
});

test("parses comma-separated rows with optional unit header and Chinese header", () => {
  const csv = "Month, EUR/MWh\nNov-26, 34.50\nDec-26, 36.75";
  const result = parsePastedCurve(csv, 12);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.periods, [
    { periodId: "Nov-26", marketPrice: "34.50" },
    { periodId: "Dec-26", marketPrice: "36.75" },
  ]);

  const zh = "周期\t价格\n2026-11\t35.10\n2026-12\t37.40";
  const zhResult = parsePastedCurve(zh, 12);
  assert.deepEqual(zhResult.errors, []);
  assert.deepEqual(zhResult.periods, [
    { periodId: "2026-11", marketPrice: "35.10" },
    { periodId: "2026-12", marketPrice: "37.40" },
  ]);
});

test("parses single-column price lists with empty periodId", () => {
  const raw = "Price\n34.50\n36.20\n39.00";
  const result = parsePastedCurve(raw, 24);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.periods, [
    { periodId: "", marketPrice: "34.50" },
    { periodId: "", marketPrice: "36.20" },
    { periodId: "", marketPrice: "39.00" },
  ]);
});

test("strips currency prefixes, suffixes, whitespace, and valid thousand separators", () => {
  const raw = [
    "2026-11\t€ 34.50",
    "2026-12\t£1,250.75",
    "2027-01\t38.25 EUR/MWh",
    "2027-02\tGBP 41.00",
    "1,050.50 EUR",
  ].join("\n");

  const result = parsePastedCurve(raw, 24);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.periods, [
    { periodId: "2026-11", marketPrice: "34.50" },
    { periodId: "2026-12", marketPrice: "1250.75" },
    { periodId: "2027-01", marketPrice: "38.25" },
    { periodId: "2027-02", marketPrice: "41.00" },
    { periodId: "", marketPrice: "1050.50" },
  ]);
});

test("rejects NaN, non-finite, negative, and malformed junk with clear line errors", () => {
  const raw = [
    "2026-11\t34.50",
    "2026-12\tNaN",
    "2027-01\tInfinity",
    "2027-02\t-12.50",
    "2027-03\t−5.00",
    "2027-04\tnot-a-price",
    "2027-05\t1,23",
  ].join("\n");

  const result = parsePastedCurve(raw, 24);
  assert.deepEqual(result.periods, [{ periodId: "2026-11", marketPrice: "34.50" }]);
  assert.equal(result.errors.length, 6);
  assert.match(result.errors[0], /Line 2:/);
  assert.match(result.errors[1], /Line 3:/);
  assert.match(result.errors[2], /Line 4:.*negative/i);
  assert.match(result.errors[3], /Line 5:.*negative/i);
  assert.match(result.errors[4], /Line 6:/);
  assert.match(result.errors[5], /Line 7:/);
});

test("caps cleanly at maxPeriods without dropping earlier valid rows", () => {
  const rows = Array.from({ length: 30 }, (_, idx) => `M${idx + 1}\t${30 + idx}.25`).join("\n");
  const result = parsePastedCurve(rows, 24);
  assert.equal(result.periods.length, 24);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.periods[0], { periodId: "M1", marketPrice: "30.25" });
  assert.deepEqual(result.periods[23], { periodId: "M24", marketPrice: "53.25" });
});

test("returns an error when pasted text contains no price rows", () => {
  assert.equal(parsePastedCurve("   \n\n  ", 24).periods.length, 0);
  assert.ok(parsePastedCurve("   \n\n  ", 24).errors.length > 0);
  assert.equal(parsePastedCurve("Period\tPrice\n", 24).periods.length, 0);
  assert.ok(parsePastedCurve("Period\tPrice\n", 24).errors.length > 0);
});

test("StorageDispatchPanel wires parsePastedCurve and TopBarStatus renders data-feed-health", () => {
  const dispatch = readFileSync(new URL("../src/components/decision/StorageDispatchPanel.tsx", import.meta.url), "utf8");
  assert.match(dispatch, /parsePastedCurve\(pasteText, MAX_STORAGE_PERIODS\)/);
  assert.match(dispatch, /data-curve-paste="true"/);

  const topbar = readFileSync(new URL("../src/components/TopBarStatus.tsx", import.meta.url), "utf8");
  assert.match(topbar, /data-feed-health=\{feedHealth\}/);
  assert.match(topbar, /export function feedHealthState\(/);
});

test("extractHubPrices maps Excel hub rows to uppercase hub keys and LngMilpFrontierSection wires it", () => {
  const res = extractHubPrices("Hub\tPrice\nttf\t€ 36.40\nNBP, 35.10 EUR/MWh");
  assert.deepEqual(res.errors, []);
  assert.deepEqual(res.pricesByHub, { TTF: "36.40", NBP: "35.10" });

  const unlabelled = extractHubPrices("36.40\n35.10");
  assert.deepEqual(unlabelled.pricesByHub, {});
  assert.ok(unlabelled.errors.length > 0);

  const milp = readFileSync(new URL("../src/components/LngMilpFrontierSection.tsx", import.meta.url), "utf8");
  assert.match(milp, /extractHubPrices\(pasteText\)/);
});
