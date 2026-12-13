/**
 * Wire types of the organisation's market access list (`GET /api/settings/market-access`,
 * WB-12): the read copy of the list the ETRM keeps, as imported. Nothing here is edited.
 */

export type MarketAccessKind = "tso" | "terminal" | "storage" | "hub" | "platform" | "counterparty";

/** `in_force` on the gas day read, or why not. */
export type MarketAccessState = "in_force" | "pending" | "suspended" | "ended" | "not_started" | "expired";

export interface MarketAccessRowDTO {
  access_id: string;
  system: string;
  kind: MarketAccessKind;
  party: string;
  party_name: string | null;
  status: "active" | "pending" | "suspended" | "ended";
  state: MarketAccessState;
  valid_from: string | null;
  valid_to: string | null;
  reference: string | null;
  changed_at_utc: string | null;
  /**
   * Whether a hub's code or a TSO's name is one the shipped network uses: the plan looks an
   * operator up by that name. `null` where there is no list of names to check against.
   */
  recognised: boolean | null;
}

export interface MarketAccessDTO {
  gas_day: string;
  rows: MarketAccessRowDTO[];
  systems: string[];
  changed_at_utc: string | null;
  /** The kinds the whole-book plan is limited by, and those it is not for want of any row. */
  planned: ("hub" | "tso" | "terminal")[];
  not_recorded: ("hub" | "tso" | "terminal")[];
  contract_id: string;
}
