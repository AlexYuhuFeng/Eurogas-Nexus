# UX Reference — Product Shell

How the product presents itself to a gas desk. AGENTS.md rules 17 and 19 point here. The backend's
provenance and fail-closed rules are unchanged by anything below; these rules govern how much of
that evidence is on screen by default.

## The shell

- Three areas in the persistent top bar, in key order 1, 2, 3: **Opportunities**, **Operations**
  and **Book**. The active area is the only strong emphasis.
- Five secondary pages sit in the account menu and Ctrl K, not in the top bar: **Contracts** and
  **Analysis** (secondary modes with their own task row), and **Settings**, **Help** and
  **Administration** (utility pages).
- At most two levels: an area, then its tabs. A screen that no longer earns a tab is parked: it
  keeps its address, Ctrl K finds it, and it opens with a way back to its area. Every earlier
  address still lands on the page that now holds the work; Decision Center stays dissolved.
- Navigation is presentation only: whether an area or tab is offered follows the caller's
  permissions, and the backend authorises every request.
- Gas day, delivery product, source freshness, streaming state and runtime status stay in the top
  bar's context strip. No sidebar, group tabs, page tabs and nested tabs at the same time.
- Dense institutional styling: a 4 px spacing scale, hairline borders, the bundled Inter face
  (never a system font stack, the wordmark included), tabular numerals, no oversized cards, no
  consumer dashboard, and no decorative gradients on working surfaces (the sign-in backdrop and
  the scroll-edge shadows are the only gradients).
- Layouts are designed at 1920x1080 and a dense 1440x900, and stay readable at 2560x1440.
  Opportunities is one screen (prices, spreads net of transport, the ranked opportunities,
  deadlines and fundamentals); a contract, auction or cargo quote opens in a drawer or its case.
  The map is the map with an information panel beside it ([LIVE_MAP.md](../ux/LIVE_MAP.md)).

## Trader-first presentation rules

Users are commercial gas traders, analysts and risk staff who trade on Trayport or exchange
screens. These rules win over any conflicting guidance; code comments cite them by number.

1. **One number, one place.** A price, spread or position appears once per page. Hub prices are
   one board, contracts down and hubs across (WD, DA, WE, BOM, three months, two quarters, two
   seasons, Cal; Bid | Offer | Last | Chg under each hub), not ticker cards plus lanes plus tables.
2. **Provenance on demand.** Slice tables, per-source quotes, source matrices and reference-index
   evidence sit behind a one-line disclosure. The default line states the as-of instant and how
   many slices are degraded; a degraded count is coloured, so it cannot be missed.
3. **Plain desk language.** On-screen text names what the trader can do, not how the store works:
   no "PostgreSQL", "runtime", "receipt-bound" or raw `CODE:detail` strings in visible copy. Codes
   stay in tooltips and evidence views.
4. **Empty states are one line** and say what would fill them, never a paragraph about what is not
   invented.
5. **History is not an action.** Expired candidates, closed alerts and decided cases are counted
   and one click away, never mixed into the actionable list.
6. **Normal operation earns no badge.** Polling is normal; only a live stream gets a chip.
   Administration posture (credentials, record counts) lives under Administration.
7. **Native units first.** Each hub in its quoted unit; conversions (p/th, $/MMBtu, the FX fix
   used) are explicit and labelled, never silent.
8. **Prices are the landing page.** The trader's first screen is the Opportunities hub board; the
   map, capacity and research are tasks.
9. **Speak the execution screen's language.** Use its product names (WD, DA, WE, BOM, Nov-26,
   Q1-27, Sum-27, Win-27, GY-27, Cal-27), "Bid / Offer", volumes in MW (continental) and th/d
   (NBP), and offer the ladder layout (products down, hubs across). Never copy any vendor's
   visual design.
10. **Simulated is never mistaken for market.** A simulated figure carries the `sim` mark beside
    the value; when every figure in a scope is simulated, one quiet source line replaces the marks
    (never a banner). A price with no licensed or public source shows "no source", never a number.
    Real and simulated quotes never compete for a best price.
11. **Accessible by default.** WCAG AA contrast in light and dark themes; scrollable regions are
    keyboard focusable.
12. **The search bar answers before it navigates** ([user guide](../user/ANSWER_BAR.md)): instant
    answers first (calculator, conversions, gas day, glossary), then looked-up figures, then a
    checked AI summary on Enter only. A conversion that needs an FX rate or a calorific value
    never runs on a silent default; a half-typed name gives no answer.
13. **The strip under the top bar is a calm instrument line, not a news ticker**
    ([user guide](../user/SITUATION_STRIP.md)). It shows what needs this person now, by role, in
    four states (hidden, quiet, urgent, expanded); every item names its source, an unsourced item
    is rejected, a demo figure carries `sim`, and a standing state is never announced twice.
14. **One structure in every language.** A control row has the same order and shape in English and
    Chinese; nothing depends on how long a label is.
15. **The top bar holds navigation, search, alerts, data status and the account, nothing else.**
    Demo mode is said once and quietly (a small badge by the mark and one account-menu line), never
    a chip on every page.
16. **Problems are listed, not pinned.** Reads that did not load are a count on the data-status
    dot whose panel names each, says why and offers the action. Only a critical state stays on
    screen (the data store not answering, the sign-in lost).
17. **Time rule.** Instants are stored and sent in UTC and shown in the reader's zone (device, UTC
    or gas-market time CET/CEST) through one formatter, always with the zone named; gas days are
    not shifted; words, months and numbers follow the app's language, never the browser's.
18. **The product never looks frozen.** Anything that waits more than about 300 ms shows that it is
    working (skeleton rows, named stages, a busy button that cannot be pressed twice), keeps the
    height of the coming result, and shows nothing for a shorter wait.
19. **Coming back is instant; nothing blanks.** A page shows its last answer at once while a newer
    one is read; a failed refresh keeps the last good answer and lists the problem.
20. **One segment language, two levels.** Page tasks are underline tabs; every in-panel choice is a
    segmented control; on a phone a segmented row scrolls inside itself, never wraps.
21. **Enums are said in words; plumbing stays with whoever acts on it.** A server code reads in
    words; internal ids, evidence references and setup notices appear only to whoever can act.
22. **Nothing floats over the next page.** A popover, dialog or sheet closes when the reader moves
    to another page, task or view.
23. **Native first; the reader's currency beside it, named.** The secondary value always names its
    rate, the rate's date and the method; a forward that cannot be derived says "Not converted";
    contract terms, tariffs and frozen evidence are never converted; simulated inputs never join a
    non-simulated total.
24. **Every task says what it is for** in one muted sentence. A missing permission names who grants
    it; a missing licence says the administrator connects it, never a prompt to buy.
25. **The live principle.** A calculation takes its inputs from the connected live and public
    sources and the firm's own records; the user picks from what exists by name (never an id box),
    manual entry is an explicit "entered by hand" choice that the result states, and swapping a
    data source changes accuracy, not the calculation.
26. **The tab row holds tabs only.** A page's actions live in the page, beside the fields they act
    on; a page header carries no button that is not a tab.
27. **On a phone the page never scrolls sideways.** At 360-430 px nothing is wider than the screen;
    wide content scrolls inside its own box with a visible affordance, and forms put labels above
    controls in one column.

Contract tests assert behaviour and data hooks, not CSS class names or exact copy, so that
presentation can improve without weakening a gate.

## Opportunities board, the small desk's screen

The one screen the desk keeps open beside its trading screen: hub prices with a chart beside them;
spreads (net of transport, the rule stated on screen) and the book (P&L per currency as a desk
estimate; position in th/d at NBP, MW on the continent) under the board; fundamentals (GB mcm/d,
continent GWh/d) under the chart. At 1920 × 1080 the page never scrolls. A bid, offer or last
flashes in the direction's colour and keeps its ▲/▼; a stale quote never flashes and carries the
stale mark.

A cell shows both figures when it holds both, each under its own source. The bid and offer come
from the best live quote (the customer's own licensed feed, else the simulated feed, which keeps
its simulated mark), and the Last is that quote's own last when it is real, else the published
daily price fetched under written consent ([DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md))
as a dated Last tagged "index" or "daily", never stale-marked and never read as a live quote; a
simulated quote's own last never takes a real dated figure's place, and the cell's hover and the
contract drawer name both sources. With only a published price the cell has no bid and no offer.
A cell no consented publisher or feed covers shows "no source" until the feed is connected. A
prompt product whose delivery window is over (yesterday's day-ahead) is not on the board and is
never counted as delayed. A delayed quote is marked on its own cell (and counted in "N delayed"); a
hub's head says "delayed" with the age of the hub's newest live quote only when every live quote the
hub holds is late, so one rarely quoted series never marks a live hub. A dated figure sits in the
Last cell as a compact marker beside the figure, its date and kind in the cell's hover, its
screen-reader text and the contract drawer; no cell paints outside its column.

**Arranging the panels.** On a desktop-width window (1200 px and up) "Arrange panels" (on the first
shown panel, or Ctrl K) lets a person move a panel (drag its bar, or the earlier, later, up and down
buttons), make it narrower, wider, shorter or taller within limits that keep it usable, hide it, and
add a hidden one back (News is hidden until added). "Done" leaves the mode; "Reset to default" puts
the built-in arrangement back. Outside the mode nothing about a panel changes, and the built-in
arrangement is exactly the screen above. The arrangement is saved per person with their preferences
(and kept on the device for an instant, offline start), so it follows them to another device; tablet
and phone keep the stacked order.
