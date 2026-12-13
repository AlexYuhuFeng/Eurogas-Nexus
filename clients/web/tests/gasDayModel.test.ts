import assert from "node:assert/strict";
import test from "node:test";

import type { DailyBalanceDTO } from "../src/api/client.ts";
import { dailyBalanceRateText } from "../src/app/model/gasDayModel.ts";

test("the daily balance names its cash-out rate from the response, never a client default", () => {
  const t = (key: string, options?: Record<string, unknown>) => `${key}${options ? JSON.stringify(options) : ""}`;
  const day = (cash_out: DailyBalanceDTO["days"][number]["cash_out"]) => ({
    gas_day: "2026-11-24", supply: 0, exchange_bought: 0, exchange_sold: 0, bilateral_bought: 0, bilateral_sold: 0,
    residual_mwh: 100, state: "long" as const, cash_out_cost: cash_out?.value ?? null, cash_out,
  });
  const balance = (...days: ReturnType<typeof day>[]): DailyBalanceDTO => ({ hub: "NBP", currency: "GBP", delivery_ratio: 1, contracts: [], days });
  const approved = balance(day({
    value: 120, currency: "GBP", basis: "assumption", rate: 1.2, rate_unit: "GBP/MWh", side: "long_discount",
    assumption_set: "Demo demo-uk-nbp balancing", assumption_version: 1,
  }));
  const text = dailyBalanceRateText(approved, t) ?? "";
  assert.ok(text.startsWith("balance.rate_source"));
  assert.ok(text.includes("\"rate\":1.2") && text.includes("Demo demo-uk-nbp balancing") && text.includes("\"version\":1"));
  const missing = balance(day({ value: null, currency: "GBP", basis: "missing", reason: "none" }));
  assert.equal(dailyBalanceRateText(missing, t), "balance.rate_missing");
  assert.equal(dailyBalanceRateText(balance(), t), null);
});
