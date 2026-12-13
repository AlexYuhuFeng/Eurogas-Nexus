import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "@/api/client";
import type { MarketAccessDTO } from "@/api/marketAccess";
import { kindKey, nameNotKnown, partyNames, stateKey, stateTone, validText } from "@/app/model/marketAccessModel";
import { formatGasDay } from "@/app/time/timeFormat";
import { DataGrid, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * Where the organisation is registered to act (WB-12): TSOs, LNG terminals, storage, hubs,
 * platforms and onboarded counterparties. The ETRM keeps the list; this is its imported copy,
 * read only. The whole-book plan trades, books new capacity and takes terminal offers only
 * where an access is in force.
 */
export function MarketAccessPanel({ t }: { t: Translate }) {
  const { i18n } = useTranslation();
  const [list, setList] = useState<MarketAccessDTO | null>(null);
  useEffect(() => {
    let live = true;
    api.marketAccess().then((response) => live && setList(response.data)).catch(() => live && setList(null));
    return () => {
      live = false;
    };
  }, []);
  if (list === null) return null; // the server has no database, or the read failed

  const day = (value: string) => formatGasDay(value, i18n.language, true);
  const open = list.not_recorded.map((kind) => t(`market_access.kinds_${kind}`));
  return (
    <section className="workspace-panel settings-panel market-access-panel" aria-labelledby="market-access-title" data-market-access="">
      <h2 id="market-access-title">{t("market_access.title")}</h2>
      <p className="panel-copy">{t("market_access.copy")}</p>
      {list.rows.length === 0 ? (
        <p className="settings-backend-message">{t("market_access.empty")}</p>
      ) : (
        <>
          <DataGrid
            id="market-access"
            label={t("market_access.title")}
            rows={list.rows}
            rowKey={(row) => `${row.system}:${row.access_id}`}
            density="compact"
            columns={[
              { id: "kind", header: t("market_access.kind"), sortable: true, value: (row) => t(kindKey(row.kind)) },
              {
                id: "party",
                header: t("market_access.party"),
                rowHeader: true,
                sortable: true,
                value: (row) => row.party,
                render: (row) => {
                  const { name, also } = partyNames(row);
                  return (
                    <>
                      <strong>{name}</strong>
                      {also && <small> {also}</small>}
                      {nameNotKnown(row) && <small className="muted" data-name-not-known=""> · {t("market_access.name_not_known")}</small>}
                    </>
                  );
                },
              },
              {
                id: "state",
                header: t("market_access.state"),
                sortable: true,
                value: (row) => t(stateKey(row.state)),
                render: (row) => <StatusBadge tone={stateTone(row.state)}>{t(stateKey(row.state))}</StatusBadge>,
              },
              { id: "valid", header: t("market_access.valid"), value: (row) => validText(row, day, t) },
              { id: "reference", header: t("market_access.reference"), value: (row) => row.reference ?? "" },
            ]}
          />
          {open.length > 0 && <p className="settings-backend-message">{t("market_access.not_recorded", { kinds: open.join(", ") })}</p>}
        </>
      )}
    </section>
  );
}
