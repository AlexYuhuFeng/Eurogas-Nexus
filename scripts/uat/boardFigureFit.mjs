// The Opportunities price board fits its panel and never cuts a figure (web client; the clipped
// Offer column and then the fifth hub pushed out of the panel, 2026-12).
//
// Layout needs a layout engine. At 1440, 1920 and 2560 this opens Opportunities, WAITS until the
// board has left its "reading" state with all five hubs and priced cells (a board read while it
// says "reading" has no figures, so no width, and cannot fail), and fails when
//   - the board's scroll wrapper (.ds-grid-wrap) scrolls sideways (scrollWidth > clientWidth),
//   - the table, or its last column, ends beyond the price panel's right edge,
//   - a cell holds more than it shows (scrollWidth > clientWidth), or ends in an ellipsis,
// first as the fixture renders, then with every Bid, Offer, Last and Chg figure set to the widest
// text the column budget is drawn for (see the budget in opportunities-screen.css), restored after.
//
// The first version of this check passed on a board 81 px too wide: it read the board three
// seconds after navigation, usually before the quotes had arrived, when every cell is empty and
// the table is narrow, and it looked for a clipping ancestor by walking up from the table, never
// reading the wrapper itself.

export const BOARD_FIT_VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

/**
 * The widest figures the budget holds, per viewport. 1920 holds 6 characters in every column (NBP
 * "184.42", the continent "99.999", a change "−9.999"); at 1920 a 7-character price in every
 * column cannot fit five hubs of Bid, Offer, Last and Chg in 1146 px at any readable size, so a price
 * of 100 EUR/MWh or more widens its column by about 8 px, which the 15 px of slack absorbs once or
 * twice. 1440 has no Last column and holds 7-character prices ("175.165") in every Bid and Offer.
 */
export function widestFor(width) {
  return width <= 1600 ? { nbp: "184.42", eur: "175.165", chg: "−9.999" } : { nbp: "184.42", eur: "99.999", chg: "−9.999" };
}

/**
 * Read in the page. Serialised by Playwright, so it holds no outside reference. With `stress` the
 * figures are replaced by `widest` first and restored after.
 */
export function readBoardFit({ stress, widest }) {
  const panel = document.querySelector('[data-opp-panel="prices"]');
  const board = panel?.querySelector('table[data-market-board="trader"]');
  if (!panel || !board) return { present: false, cells: 0, clipped: [], sideways: null, beyond: null, hubs: 0, priced: 0, reading: 0, dated: 0, simulated: 0 };
  const wrap = board.closest(".ds-grid-wrap");
  const restore = [];
  if (stress) {
    for (const td of board.querySelectorAll('tbody td[data-col*="-"]')) {
      const col = td.getAttribute("data-col") ?? "";
      const flash = td.querySelector(".ds-cell-flash");
      if (!flash || td.classList.contains("is-empty")) continue;
      if (td.querySelector(".trader-published-day, .trader-published-kind, .trader-no-source")) continue;
      const kind = col.endsWith("-chg") ? "chg" : col.startsWith("NBP-") ? "nbp" : "eur";
      for (const node of flash.childNodes) {
        if (node.nodeType === 3 && /\d/.test(node.textContent ?? "")) {
          restore.push([node, node.textContent]);
          node.textContent = widest[kind];
        }
      }
    }
  }
  const clipped = [];
  let cells = 0;
  for (const td of board.querySelectorAll("tbody td[data-col*='-']")) {
    cells += 1;
    if (td.scrollWidth > td.clientWidth + 1 && !td.classList.contains("is-empty")) {
      clipped.push(`${td.closest("tr")?.getAttribute("data-record-id") ?? "?"} ${td.getAttribute("data-col")}: "${(td.textContent ?? "").trim().slice(0, 24)}" needs ${td.scrollWidth} px in ${td.clientWidth} px`);
    } else if (/…$/.test((td.textContent ?? "").trim())) {
      clipped.push(`${td.getAttribute("data-col")}: ends in an ellipsis`);
    }
  }
  const sideways = wrap && wrap.scrollWidth > wrap.clientWidth + 1 ? `the board's wrapper holds ${wrap.scrollWidth} px in ${wrap.clientWidth} px` : null;
  const panelRight = panel.getBoundingClientRect().right;
  const lastHead = [...board.querySelectorAll("thead tr:last-child th")].pop();
  const edge = Math.max(board.getBoundingClientRect().right, lastHead?.getBoundingClientRect().right ?? 0);
  const beyond = edge > panelRight + 1 ? `the board ends at ${Math.round(edge)}, the panel at ${Math.round(panelRight)}` : null;
  const result = {
    present: true,
    cells,
    clipped: clipped.slice(0, 6),
    sideways,
    beyond,
    hubs: board.querySelectorAll('thead [data-select^="curve:"]').length,
    priced: board.querySelectorAll('tbody td[data-cell]:not(.is-empty)').length,
    reading: board.querySelectorAll("[data-reading]").length,
    dated: board.querySelectorAll(".trader-published-tag").length,
    simulated: board.querySelectorAll(".ds-cell-mark[data-state='simulated']").length,
  };
  for (const [node, text] of restore) node.textContent = text;
  return result;
}

/** Whether the board is ready to be measured (pure; also runs in the page via its source). */
export function boardReady(read) {
  return read.present && read.hubs >= 5 && read.reading === 0 && read.priced > 0;
}

/** The problems in one reading (pure, so a unit test can run it on made-up readings). */
export function boardFitProblems(read, label) {
  if (!read.present) return [`${label}: no Opportunities price board`];
  if (!boardReady(read)) return [`${label}: the board was not ready to measure (${read.hubs} hubs, ${read.priced} priced cells, ${read.reading} still reading)`];
  const problems = read.clipped.map((cell) => `${label}: a figure is cut: ${cell}`);
  if (read.sideways) problems.push(`${label}: the board scrolls sideways: ${read.sideways}`);
  if (read.beyond) problems.push(`${label}: the board runs past its panel: ${read.beyond}`);
  return problems;
}

export async function boardFigureFitCheck(page, { base, recordFailure, failures }) {
  const scope = "market/board-figure-fit";
  const viewport = page.viewportSize();
  try {
    for (const size of BOARD_FIT_VIEWPORTS) {
      await page.setViewportSize(size);
      await page.goto(`${base}/?workspace=market&task=board`, { waitUntil: "domcontentloaded" });
      await page.locator('[data-opp-panel="prices"] table[data-market-board="trader"]').waitFor({ state: "visible", timeout: 30_000 });
      // Until the quotes have been read: five hubs, priced cells, nothing still "reading".
      const ready = await page
        .waitForFunction((fn) => { const read = new Function(`return (${fn})`)()({ stress: false, widest: {} }); return read.present && read.hubs >= 5 && read.reading === 0 && read.priced > 0; }, readBoardFit.toString(), { timeout: 45_000 })
        .then(() => true, () => false);
      if (!ready) recordFailure(failures, scope, `${size.width}px: the board never left its reading state with five hubs and priced cells`);
      await page.waitForTimeout(1_500);
      for (const stress of [false, true]) {
        const read = await page.evaluate(readBoardFit, { stress, widest: widestFor(size.width) });
        const label = `${size.width}px${stress ? " (widest figures)" : ""}`;
        for (const problem of boardFitProblems(read, label)) recordFailure(failures, scope, problem);
        if (!stress && read.present) console.log(`board-figure-fit ${label}: ${read.hubs} hubs, ${read.priced} priced cells, ${read.dated} dated chips, ${read.simulated} simulated dots`);
      }
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}
