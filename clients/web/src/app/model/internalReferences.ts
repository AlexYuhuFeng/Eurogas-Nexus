/**
 * Internal implementation references never reach a trader (AGENTS rule 17; UX_REFERENCE rule 21).
 *
 * Some server descriptions of a data source still name the script that loads it
 * ("... (scripts/ops/ingest_remit_iip.py) ...") or the setting that configures it
 * (`EUROGAS_NEXUS_LLM_BASE_URL`). Those are operator detail: a parenthetical that only names one is
 * dropped, and any other mention reads as an operational phrase. The server text is the source of
 * truth and is not changed; this is how it is shown.
 */

type Translate = (key: string, options?: Record<string, unknown>) => string;

const SCRIPT = String.raw`scripts\/[\w./*-]+`;
const SETTING = String.raw`EUROGAS_NEXUS_[A-Z0-9_*]+`;
const MENTION = `(?:${SCRIPT}|${SETTING})`;
// A parenthetical made of nothing else than such references, with its leading space.
const BARE_PARENTHETICAL = new RegExp(String.raw`\s*\(\s*${MENTION}(?:\s*[,;]\s*${MENTION})*\s*\)`, "g");
const SCRIPT_MENTION = new RegExp(SCRIPT, "g");
const SETTING_MENTION = new RegExp(SETTING, "g");

/** The text with script paths and setting names removed or put in operational words. */
export function withoutInternalReferences(text: string, t?: Translate): string {
  if (!text) return text;
  return text
    .replace(BARE_PARENTHETICAL, "")
    .replace(SCRIPT_MENTION, t ? t("internal.scheduled_import") : "a scheduled import")
    .replace(SETTING_MENTION, t ? t("internal.server_setting") : "a server setting");
}
