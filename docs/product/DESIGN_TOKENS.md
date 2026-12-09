# Design tokens

Every size, radius, duration and colour value the web client draws with is written once, in
`clients/web/src/styles/tokens.css`. Components use its semantic roles and steps, never a raw
value and never a palette name; light and dark redefine the same roles. The token values, the
type scale and the primitives in `clients/web/src/components/ui/` are the reference; the tests
in `clients/web/tests` (`designTokens`, `tokenContrast`, `motionContract`, `iconSet`) hold them.
This page says how to work with the lint and the geometry audit.

## The lint

`clients/web/scripts/cssTokenLint.mjs`, run by `clients/web/tests/cssTokenLint.test.ts` (so by `npm test`,
which CI runs) and by `npm run lint:css`. In a converted stylesheet it fails on:

- a raw colour (hex, `rgb()`/`hsl()`/…, or a named colour), outside mask properties;
- a font size that is not `var(--ds-text-xs|sm|base|md|xl|num)` (no px, em, rem);
- a radius that is not `var(--ds-radius-sm|md|pill)` or `0`;
- a `height`/`min-height`/`max-height` literal between 18 and 48 px (control-sized: use a token);
- a weight other than 400, 500, 600;
- a legacy variable or a deprecated `--ds-*` alias.

Files not yet converted are listed with their count in
`clients/web/scripts/css-token-baseline.json`. A listed count may only fall; when it falls the
test asks for `npm run lint:css -- --update`, which lowers counts and drops clean files but
never raises a count or adds a file. The test also caps the number of listed files and the total.

## Converting a file

1. `node scripts/cssTokenConvert.mjs src/path/file.css` rewrites what has one right answer:
   legacy variables to roles, fallbacks inside `var(--ds-*)`, rem sizes on the scale, radii.
2. `node scripts/cssTokenLint.mjs --list src/path/file.css` lists the rest. Decide each: a
   colour becomes a role (or a `color-mix` of roles), a control height becomes
   `--ds-control-sm`/`--ds-control`, a row `--ds-row`, an `em` size a step.
3. `npm run lint:css -- --update` and lower the caps in `clients/web/tests/cssTokenLint.test.ts`.
4. Look at the screens the file styles in both themes, and run the geometry audit.

## Geometry audit

`scripts/uat/geometry_audit.mjs` loads the key screens (Today, Prices, Network, Position,
Limits, Source Center) at 1440 and 1366 px in a real browser and counts the distinct font sizes,
weights, control heights and radii the browser computes, plus controls under 24 px, numeric
cells without tabular figures and shadows. It compares them with
`scripts/uat/geometry_budget.json`, including the count of values off the token scale, and
exits 1 when a budget is exceeded. Clickable table rows and cards are reported apart from
controls; MapLibre's own controls are excluded.

Run it against a running API and Vite server with a development
sign-in:

```bash
EUROGAS_UAT_BASE_URL=http://127.0.0.1:3000 \
EUROGAS_NEXUS_DEV_LOGIN_USERNAME=... EUROGAS_NEXUS_DEV_LOGIN_PASSWORD=... \
node scripts/uat/geometry_audit.mjs            # --report to print without failing
```

The CI browser-acceptance job runs it with `--report` after the sweep and keeps the JSON with
the evidence. The budgets were measured on the demo desk (`scripts/demo/seed_demo_desk.py`); the
job seeds the UAT fixture instead, so the step fails nothing until the budgets are confirmed on
that data. Then drop `--report`.
