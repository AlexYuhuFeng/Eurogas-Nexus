# Trader integration pilot

The target is the desk's ETRM. Its reports, exports and API are documented
by its vendor; the owner holds the reference.
The pilot mapping in examples/integrations/etrm_pilot is synthetic and must be
matched to the customer's approved report. Keep the ETRM the source of record.

Set EUROGAS_NEXUS_DEAL_FORMATS_DIR in a test process to
examples/integrations/etrm_pilot and run scripts/ops/check_deal_format.py for each
CSV with --format etrm_pilot. The API regression imports the initial,
amended, repeated and cancelled files into a scoped book and checks version
history. Before production, reconcile one customer book against the
customer's position report. Confirm stable trade/leg IDs, cancellation
semantics, units, delivery dates, revision order and report cutoff. The
synthetic test does not establish customer-specific reconciliation.

Use the [Excel task pane](../../clients/excel/README.md) for governed CSV
snapshots and [Power Query](../sdk/POWER_QUERY.md) for refresh. Sideload Excel
and verify saved file restrictions with the customer's administrator.

Generate a local Teams payload with:

```sh
python -m scripts.research.teams_case_card eta_revised https://nexus.example/cases/demo --nexus-origin https://nexus.example
```

Replace the example with the actual authenticated case URL supplied by the
app. The formatter emits only a fixed event name and an HTTPS link on the
configured Nexus origin. A customer-approved Teams Workflow can accept the
payload in a lab. Verify channel routing, deduplication, authenticated link
access and failure handling before connecting alerts. This tool sends no
messages and owns no webhook secrets.
