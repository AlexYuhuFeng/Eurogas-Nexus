// The Opportunities price board never cuts a figure (web client; the clipped Offer column, 2026-12).
//
// A rule that clipped board cells (overflow hidden with an ellipsis) turned "182.42" into "182.…" in
// every Offer cell: the figure had always been a few pixels wider than its fixed column and had
// simply spilled into the padding. Layout needs a layout engine: at 1440, 1920 and 2560 this opens
// Opportunities and fails when
//   - a price-board cell holds more than it shows (scrollWidth > clientWidth), or ends in an ellipsis,
//   - the board scrolls sideways inside its panel (a column that could not grow),
// first as the fixture renders (simulated quotes and, where the fixture holds one, a dated figure),
// then with every Bid, Offer, Last and Chg figure set to the widest realistic text (NBP "184.42",
// the continent "175.165", a change "−12.345") and the dated chip present, restored afterwards.

export const BOARD_FIT_VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

/** The widest realistic figure per column kind (character budget: 6 to 7 characters). */
export const WIDEST = { nbp: "184.42", eur: "175.165", chg: "−12.345" };

/**
 * Read in the page; `stress` sets the widest text first and restores it. Serialised by Playwright,
 * so it holds no outside reference (the widest strings are passed in as `widest`).
 */
export function readBoardFit({ stress, widest }) {
  const board = document.querySelector('[data-opp-panel="prices"] table[data-market-board="trader"]');
  if (!board) return { present: false, cells: 0, clipped: [], sideways: null, dated: 0, simulated: 0 };
  const restore = [];
  if (stress) {
    for (const td of board.querySelectorAll('tbody td[data-col*="-"]')) {
      const col = td.getAttribute("data-col") ?? "";
      const flash = td.querySelector(".ds-cell-flash");
      if (!flash || td.classList.contains("is-empty")) continue;
      const kind = col.endsWith("-chg") ? "chg" : col.startsWith("NBP-") ? "nbp" : "eur";
      if (td.querySelector(".trader-published-day, .trader-published-kind, .trader-no-source")) continue;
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
      clipped.push(`${td.getAttribute("data-cell") ?? td.getAttribute("data-col")}: "${(td.textContent ?? "").trim().slice(0, 24)}" needs ${td.scrollWidth} px in ${td.clientWidth} px`);
    } else if (/…$/.test((td.textContent ?? "").trim())) {
      clipped.push(`${td.getAttribute("data-col")}: ends in an ellipsis`);
    }
  }
  let scroller = board.parentElement;
  while (scroller && scroller !== document.body && scroller.scrollWidth <= scroller.clientWidth + 1) scroller = scroller.parentElement;
  const sideways = scroller && scroller !== document.body && getComputedStyle(scroller).overflowX !== "visible"
    ? `${scroller.className || scroller.tagName}: ${scroller.scrollWidth} px of ${scroller.clientWidth} px`
    : null;
  const result = {
    present: true,
    cells,
    clipped: clipped.slice(0, 6),
    sideways,
    dated: board.querySelectorAll(".trader-published-tag").length,
    simulated: board.querySelectorAll(".ds-cell-mark[data-state='simulated']").length,
  };
  for (const [node, text] of restore) node.textContent = text;
  return result;
}

/** The problems in one reading (pure, so a unit test can run it on made-up readings). */
export function boardFitProblems(read, label) {
  if (!read.present) return [`${label}: no Opportunities price board`];
  const problems = read.clipped.map((cell) => `${label}: a figure is cut: ${cell}`);
  if (read.sideways) problems.push(`${label}: the board scrolls sideways (${read.sideways}): a column could not grow`);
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
      await page.waitForTimeout(3_000);
      for (const stress of [false, true]) {
        const read = await page.evaluate(readBoardFit, { stress, widest: WIDEST });
        const label = `${size.width}px${stress ? " (widest figures)" : ""}`;
        for (const problem of boardFitProblems(read, label)) recordFailure(failures, scope, problem);
        if (!stress && read.present && read.simulated === 0) console.log(`board-figure-fit ${label}: no simulated dot on this fixture (nothing to place beside the figures)`);
        if (!stress && read.present && read.dated === 0) console.log(`board-figure-fit ${label}: no dated figure beside a quote on this fixture; the widest-figure pass still sizes the columns`);
      }
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}
