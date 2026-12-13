/**
 * Trader-facing copy: no internal script paths or setting names, plurals that agree with their
 * number, no doubled words, and a clear reason when a LAN sign-in cannot hold its session.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { withoutInternalReferences } from "../src/app/model/internalReferences.ts";
import { insecureSessionCookieSuspected } from "../src/stores/authGate.ts";

const read = (name: string) => JSON.parse(readFileSync(new URL(`../src/i18n/${name}.json`, import.meta.url), "utf8")) as Record<string, string>;
const en = read("en");
const zh = read("zh");

test("a script path in a source description is dropped or put in operational words", () => {
  assert.equal(
    withoutInternalReferences("UMMs from TSOs (scripts/ops/ingest_remit_entsog.py), stored with the REMIT outages."),
    "UMMs from TSOs, stored with the REMIT outages.",
  );
  assert.equal(
    withoutInternalReferences("Loaded by scripts/ops/ingest_remit_iip.py every hour."),
    "Loaded by a scheduled import every hour.",
  );
  assert.equal(
    withoutInternalReferences("Set EUROGAS_NEXUS_LLM_BASE_URL first."),
    "Set a server setting first.",
  );
  assert.equal(withoutInternalReferences("Plain text stays."), "Plain text stays.");
});

test("no trader-facing locale string names a script path or a setting", () => {
  for (const [name, table] of [["en", en], ["zh", zh]] as const) {
    for (const [key, value] of Object.entries(table)) {
      assert.doesNotMatch(value, /scripts\/[\w./-]+\.py|EUROGAS_NEXUS_[A-Z_]+/, `${name} ${key}`);
    }
  }
});

test("counts agree with their noun in English and keep their keys in Chinese", () => {
  for (const base of ["context.sources_need_action", "status.chip.attention_count", "status.indicator_count", "data.pill.delayed", "data.pill.delayed_suffix"]) {
    assert.equal(base in en, false, `${base} is plural-only`);
    for (const form of ["one", "other"]) {
      assert.ok(`${base}_${form}` in en, `en ${base}_${form}`);
      assert.ok(`${base}_${form}` in zh, `zh ${base}_${form}`);
    }
  }
  assert.equal(en["context.sources_need_action_one"], "{{count}} source needs action");
  assert.equal(en["status.indicator_count_one"], "{{count}} needs attention");
  // The delayed count is a number of sources, not minutes: the words say so.
  assert.equal(en["data.pill.delayed_suffix_other"], "{{count}} sources delayed");
});

test("the Sent step does not say 'sent' twice", () => {
  assert.equal(en["ops.sheet.step.sent"], "Sent");
  assert.equal(en["ops.sheet.step.sent_some"], "{{sent}} of {{count}}");
  assert.doesNotMatch(zh["ops.sheet.step.sent_some"], /已发送/);
});

test("the position grid does not append the unit to a header that already names it", () => {
  assert.equal(en["position.physical"], "Physical (MWh)");
  const source = readFileSync(new URL("../src/components/PositionLadderPanel.tsx", import.meta.url), "utf8");
  assert.match(source, /ladderColumn\(ladder, "physical_mwh", t, t\("position\.physical"\)\)/);
  assert.doesNotMatch(source, /`\$\{t\("position\.physical"\)\} \(MWh\)`/);
});

test("New case reads as a button, not as a quiet disclosure line", () => {
  const panel = readFileSync(new URL("../src/components/DecisionCasePanel.tsx", import.meta.url), "utf8");
  assert.match(panel, /<Fold summary=\{t\("decision_case\.new"\)\} className="ds-fold-action"/);
  const css = readFileSync(new URL("../src/components/ui/primitives.css", import.meta.url), "utf8");
  assert.match(css, /\.ds-fold-action > \.ds-fold-summary \{[^}]*background: var\(--ds-ink\)/);
});

test("a 200 sign-in whose session then reads 401 on a LAN http address is named as the Secure cookie", () => {
  const lan = { loginAccepted: true, identityDenied: true, protocol: "http:", hostname: "192.168.1.20" };
  assert.equal(insecureSessionCookieSuspected(lan), true);
  assert.equal(insecureSessionCookieSuspected({ ...lan, hostname: "desk.corp.example" }), true);
  // Secure contexts and ordinary failures are not this problem.
  assert.equal(insecureSessionCookieSuspected({ ...lan, protocol: "https:" }), false);
  for (const hostname of ["localhost", "127.0.0.1", "[::1]", "eurogas.localhost", ""]) {
    assert.equal(insecureSessionCookieSuspected({ ...lan, hostname }), false, hostname);
  }
  assert.equal(insecureSessionCookieSuspected({ ...lan, loginAccepted: false }), false);
  assert.equal(insecureSessionCookieSuspected({ ...lan, identityDenied: false }), false);
  assert.match(en["auth.error_https_required"], /^HTTPS required for LAN sign-in \(Secure session cookie\)/);
  assert.ok("auth.error_https_required" in zh);
});
