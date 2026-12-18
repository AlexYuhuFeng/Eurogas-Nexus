# Eurogas Nexus: rules for agents

Rule numbers are cited from code and tests; keep them stable.

1. This file is the only instruction file for agents. Do not add hand-off, entry-point, plan,
   status or execution-log documents to the repository: work items and specs go to GitHub
   issues, history is git and pull requests, decisions are one line each in `docs/DECISIONS.md`,
   and a hand-off note between sessions is written outside the repository (owner, 2026-12-05).
2. A rule a machine can check is a test or lint, not prose. When a failure recurs, add the check;
   its failure message states the rule. Documents that remain are for people doing a job outside
   coding (manual, operations, deployment, legal, security, SDK reference).
3. One session plans, reviews and integrates; bounded implementation goes to implementer agents.
   Every change is reviewed and tested by someone who did not write it before it is committed to
   `main`. Credentials stay outside the repository.
4. No big-bang rewrite.
5. No new microservices/Kubernetes/Kafka/service mesh/datastore without a reviewed ADR and
   measured need.
6. Preserve FastAPI, React, Tauri, PostgreSQL/Alembic and existing security/release/DR foundations
   unless an approved migration says otherwise.
7. Work mode/persona never grants backend authority.
8. No trade execution, order submission, nomination or settlement. The product may pre-fill an
   order in the firm's own execution tool; a trader confirms every order there, and the product
   never sends one by itself (owner, 2026-11-27). The ETRM is the sole authoritative record of
   trades. The product may keep a provisional copy of the desk's trades, from the venues' trade
   feeds and from a phone trade recorded once. Once a named trader confirms such an
   already-executed trade in the product, the product may book it in the ETRM through the ETRM's
   own import interface, never its database, as a new booking pending the ETRM's own validation
   (middle office validates it there); every submission is idempotent and audited (who confirmed,
   when, what was sent, the ETRM's answer). The product never amends or cancels a booking in the
   ETRM, and the ETRM's booking replaces the copy and wins on any difference (owner, 2026-12-18;
   replaces pre-fill only, 2026-12-04).
9. A new page needs a job and workflow that no existing page serves; otherwise the capability
   joins the page whose job it serves. A technical module earns no page because it exists, and
   each piece of information has one home: link to the page that owns it instead of repeating it
   (owner, 2026-12-04).
10. Use bounded tasks, focused tests and deterministic gates.
11. Stop and ask a person before: broadening commercial-data access; weakening a security
    control; materially changing an accepted decision; a destructive database migration; new
    major infrastructure (rule 5); Web and Desktop business behaviour diverging; crossing into
    execution, nomination or settlement (rule 8); acting on an ambiguous provider licence or
    entitlement; accepting an unexpected material change in a deterministic numerical result or
    a golden scenario outside tolerance; removing a release, DR or security foundation. Also
    stop when work fails repeatedly for architectural reasons.
12. Never commit secrets.
13. Never run two active autonomous supervisors against the same working tree.
14. No automatic push/merge unless separately authorised by a human.
15. Before every push run `scripts/ci/pre_push_check.sh` (install it as `.git/hooks/pre-push`).
16. A push to `main` is not done until the hosted CI run for that commit is green
    (`scripts/ci/main_is_green.sh`). If it is red, fixing it comes before any new feature work.
    Prefer a pull request with required checks (`docs/engineering/CI_AND_BRANCH_PROTECTION.md`).
17. Users are commercial gas traders, analysts and risk staff who trade on Trayport or
    exchange screens. Follow `docs/product/UX_REFERENCE.md` "Trader-first presentation
    rules": desk names and native units, prices first, provenance on demand, and no
    simulated price that can be read as a market price.
18. The product is sold commercially: no dependency, dataset, tile service or API whose
    terms exclude commercial use (see `docs/legal/`). Licensed market data comes only
    through the customer's own entitlement.
19. Live by default (owner, 2026-11-19). A calculation takes its inputs from connected live or
    public sources and from the firm's own records; the user chooses from what exists (a picker
    of valid contracts in execution, not a typed contract id). Manual entry stays possible where
    it is needed, and the result then states which inputs were entered by hand. Changing a data
    source (a licensed vessel feed instead of public AIS) changes accuracy, never the
    calculation. What the desk needs and is publicly published, the product fetches from where
    it is published, when it is published, only where the publisher's terms allow storing it
    (recorded in `docs/legal/DATA_SOURCE_TERMS.md`), and tells the desk; what may not be fetched
    is kept by hand, marked so, with a dated reminder to check it against the publisher's page
    (owner, 2026-11-28).
20. Keep the firm's private names out of the repository: never name the firm's own ETRM product
    or its counterparties in code, tests, docs or samples; samples use invented names and say so
    (desk review, 2026-12-03).
