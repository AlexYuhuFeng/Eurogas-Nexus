/**
 * Settings → Organisation → AI (administrators): the one switch for every AI feature, what the
 * model may be sent, and the model the installation is configured to call (small-desk plan 3.6).
 *
 * Shown plainly: whether AI is on, which provider and model, whether the model is on the firm's
 * own network, the time limits, and each data category with its own switch (all off until an
 * administrator allows them). Turning AI or a category on is a security-relevant change and
 * waits for a second administrator where four eyes are required; turning it off takes effect at
 * once. The endpoint itself is installation configuration (EUROGAS_NEXUS_LLM_*), named here.
 */
import { useCallback, useEffect, useState } from "react";

import { api, type AiSettingsDTO, type AiUsageDTO } from "@/api/client";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export function AiSettingsPanel({ t }: { t: Translate }) {
  const [settings, setSettings] = useState<AiSettingsDTO | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [usage, setUsage] = useState<AiUsageDTO | null>(null);

  useEffect(() => {
    api
      .aiUsage(30)
      .then((response) => setUsage(response.data))
      .catch(() => setUsage(null));
  }, []);

  const read = useCallback(async () => {
    try {
      const response = await api.aiSettings();
      setSettings(response.data);
      return response.data;
    } catch {
      setMessage(t("preferences.unavailable"));
      return null;
    }
  }, [t]);

  useEffect(() => {
    void read();
  }, [read]);

  const save = async (patch: { ai_enabled?: boolean; ai_data_sharing?: Record<string, boolean> }) => {
    setBusy(true);
    try {
      await api.saveAiSettings(patch);
      const now = await read();
      const applied =
        now !== null &&
        (patch.ai_enabled === undefined || now.enabled === patch.ai_enabled) &&
        Object.entries(patch.ai_data_sharing ?? {}).every(([key, value]) => now.sharing[key] === value);
      setMessage(t(applied ? "preferences.organisation_saved" : "ai.settings.pending"));
    } catch {
      setMessage(t("preferences.save_failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="workspace-panel settings-panel settings-ai-panel" aria-labelledby="settings-ai-title" data-ai-settings="">
      <h2 id="settings-ai-title">{t("ai.settings.title")}</h2>
      <p className="panel-copy">{t("ai.settings.help")}</p>
      {settings && (
        <>
          <label className="settings-checkbox">
            <input
              type="checkbox"
              checked={settings.enabled}
              disabled={busy}
              data-ai-master=""
              onChange={(event) => void save({ ai_enabled: event.target.checked })}
            />
            {t("ai.settings.master")}
          </label>
          <p className="settings-preference-hint" data-ai-state={settings.reason}>
            {t(`ai.state.${settings.reason}`)}
          </p>
          <dl className="settings-ai-facts">
            <dt>{t("ai.settings.provider")}</dt>
            <dd>
              {settings.provider
                ? `${settings.provider.name} · ${settings.provider.model}${settings.provider.self_hosted ? ` · ${t("ai.settings.self_hosted")}` : ""}`
                : t("ai.settings.no_provider")}
            </dd>
            <dt>{t("ai.settings.timeouts")}</dt>
            <dd>{t("ai.settings.timeouts_value", { interactive: settings.timeouts_seconds.interactive, draft: settings.timeouts_seconds.draft })}</dd>
          </dl>
          <p className="settings-preference-hint">{t("ai.settings.endpoint_help")}</p>
          <fieldset className="settings-language-set">
            <legend>{t("ai.settings.sharing")}</legend>
            {settings.sharing_categories.map((row) => (
              <label key={row.category} className="settings-checkbox">
                <input
                  type="checkbox"
                  checked={row.allowed}
                  disabled={busy}
                  data-ai-sharing={row.category}
                  onChange={(event) => void save({ ai_data_sharing: { [row.category]: event.target.checked } })}
                />
                {t(`ai.sharing.${row.category}`)}
              </label>
            ))}
            <p className="settings-preference-hint">{t("ai.settings.sharing_help")}</p>
          </fieldset>
        </>
      )}
      {usage && <AiUsageTable usage={usage} t={t} />}
      {message && <p className="settings-backend-message" role="status">{message}</p>}
    </section>
  );
}

/** What the AI calls came to, per day, use and provider; every figure is the server's own sum. */
function AiUsageTable({ usage, t }: { usage: AiUsageDTO; t: Translate }) {
  const cost = (row: { cost: Record<string, string>; unpriced_calls: number }) => {
    const parts = Object.entries(row.cost).map(([currency, amount]) => `${amount} ${currency}`);
    if (row.unpriced_calls > 0) parts.push(t("ai.usage.unpriced", { count: row.unpriced_calls }));
    return parts.join(" · ") || "–";
  };
  return (
    <section className="settings-ai-usage" aria-labelledby="settings-ai-usage-title" data-ai-usage="">
      <h3 id="settings-ai-usage-title">{t("ai.usage.title", { days: usage.days })}</h3>
      {usage.rows.length === 0 ? (
        <p className="settings-preference-hint">{t("ai.usage.empty")}</p>
      ) : (
        <table className="settings-ai-usage-table">
          <thead>
            <tr>
              <th scope="col">{t("ai.usage.day")}</th>
              <th scope="col">{t("ai.usage.feature")}</th>
              <th scope="col">{t("ai.usage.provider")}</th>
              <th scope="col">{t("ai.usage.calls")}</th>
              <th scope="col">{t("ai.usage.answered")}</th>
              <th scope="col">{t("ai.usage.cache_hits")}</th>
              <th scope="col">{t("ai.usage.fallbacks")}</th>
              <th scope="col">{t("ai.usage.tokens")}</th>
              <th scope="col">{t("ai.usage.cost")}</th>
              <th scope="col">{t("ai.usage.latency")}</th>
            </tr>
          </thead>
          <tbody>
            {usage.rows.map((row) => (
              <tr key={`${row.day}-${row.feature}-${row.provider}`}>
                <td>{row.day}</td>
                <td>{row.feature}</td>
                <td>{row.provider}</td>
                <td>{row.calls}</td>
                <td>{row.outcomes.answered ?? 0}</td>
                <td>{row.cache_hits}</td>
                <td>{row.fallbacks}</td>
                <td>{`${row.input_tokens} / ${row.output_tokens}`}</td>
                <td>{cost(row)}</td>
                <td>{`${row.latency_ms_avg ?? "–"} / ${row.latency_ms_max}`}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={3}>{t("ai.usage.total")}</th>
              <td>{usage.total.calls}</td>
              <td>{usage.total.outcomes.answered ?? 0}</td>
              <td>{usage.total.cache_hits}</td>
              <td>{usage.total.fallbacks}</td>
              <td>{`${usage.total.input_tokens} / ${usage.total.output_tokens}`}</td>
              <td>{cost(usage.total)}</td>
              <td>{`${usage.total.latency_ms_avg ?? "–"} / ${usage.total.latency_ms_max}`}</td>
            </tr>
          </tfoot>
        </table>
      )}
    </section>
  );
}
