# Deal capture fixtures

Invented trades, traders, counterparties and prices, laid out after the public descriptions
of the EEX and ICE export layouts (see the notes at the top of
`src/eurogas_nexus/reference_data/deal_formats/*.toml`). They are not real exports and do not
prove the layouts match the desk's files.

`etrm_bookings_day1.csv` is an invented ETRM bookings export in the `etrm.bookings.v1` columns
(`docs/integration/ETRM_ERP_IMPORT_CONTRACTS.md`): one booking carries the Nexus trade id, one
only the venue's reference, one differs in volume, one is cancelled, one has no trade here and
one is in another book.
