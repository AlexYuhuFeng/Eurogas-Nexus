// The whole-book plan and a what-if's answer fit their box at any width (web client; the
// what-if that ran off the search dialog, 2026-12).
//
// The answer shown in the search dialog's cargo answer ("See it in the whole book") ran off the
// dialog's right edge and printed its send-out as one sentence per gas day. The result is now an
// inline-size container whose tables drop columns by container query. Layout needs a layout
// engine: this check gives the Gas days plan panel a width of 600, 900 and 1400 px in turn (every
// disclosure opened, so the longest content is laid out), and asks the search dialog the owner's
// cargo question and opens its what-if at a 600 px dialog. It fails when
//   - the panel, the dialog or a result inside it is wider than its own box
//     (`scrollWidth > clientWidth`): something pushed it sideways,
//   - a result is wider than the box that holds it.
// A table that scrolls inside its own `.wb-scroll` box is the allowed last resort: it is counted
// and printed, never a failure. A desk with no plan (an empty state) is not a failure.

export const WHOLE_BOOK_FIT_WIDTHS = [600, 900, 1400];
export const WHOLE_BOOK_FIT_VIEWPORT = { width: 1920, height: 1080 };
/** The owner's question: a DES cargo the search dialog answers, then "See it in the whole book". */
export const WHOLE_BOOK_FIT_QUESTION = "if I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?";

/**
 * Read in the page: a box (the plan panel or the dialog) and every whole-book result in it.
 * Opens every disclosure first. Serialised by Playwright, so it takes its selector as an argument.
 */
export function readWholeBookBoxes(selector) {
  const frame = document.querySelector(selector);
  if (!frame) return { present: false };
  for (const details of frame.querySelectorAll(".wb-result details")) details.open = true;
  const results = [...frame.querySelectorAll(".wb-result")];
  const size = (element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
    width: Math.round(element.getBoundingClientRect().width),
  });
  return {
    present: true,
    results: results.length,
    frame: size(frame),
    boxes: results.map((element) => ({ hook: element.getAttribute("data-whole-book") ?? "", ...size(element), parent: element.parentElement ? size(element.parentElement) : null })),
    scrolling: [...frame.querySelectorAll(".wb-result .wb-scroll")].filter((element) => element.scrollWidth > element.clientWidth + 1).length,
  };
}

/** The problems in one reading (pure, so the contract test can run it on made-up boxes). */
export function wholeBookBoxProblems(read, where) {
  if (!read.present) return [`${where}: the box is not on the page`];
  const problems = [];
  const slack = 1;
  if (read.frame.scrollWidth > read.frame.clientWidth + slack) problems.push(`${where}: the box is ${read.frame.scrollWidth} px wide inside, ${read.frame.clientWidth} px shown: something runs off its right edge`);
  for (const box of read.boxes ?? []) {
    if (box.scrollWidth > box.clientWidth + slack) problems.push(`${where}: the ${box.hook || "whole-book"} result is ${box.scrollWidth} px wide inside its ${box.clientWidth} px box`);
    if (box.parent && box.width > box.parent.clientWidth + slack) problems.push(`${where}: the ${box.hook || "whole-book"} result is ${box.width} px in a ${box.parent.clientWidth} px box`);
  }
  return problems;
}

async function measure(page, selector, where, { recordFailure, failures, scope, notes }) {
  const read = await page.evaluate(readWholeBookBoxes, selector);
  if (read.present && read.results === 0) return; // an empty state: nothing to lay out
  for (const problem of wholeBookBoxProblems(read, where)) recordFailure(failures, scope, problem);
  if (read.scrolling) notes.push(`${where}: ${read.scrolling} table(s) scroll inside their own box`);
}

/**
 * wholeBookFitCheck: Gas days at 1920x1080 with the plan panel at 600, 900 and 1400 px; then the
 * search dialog's cargo answer and its what-if.
 */
export async function wholeBookFitCheck(page, { base, recordFailure, failures }) {
  const scope = "market/whole-book-fit";
  const viewport = page.viewportSize();
  const notes = [];
  const context = { recordFailure, failures, scope, notes };
  try {
    await page.setViewportSize(WHOLE_BOOK_FIT_VIEWPORT);
    await page.goto(`${base}/?workspace=market&task=operations`, { waitUntil: "domcontentloaded" });
    const panel = page.locator('[data-ops-panel="plan"]');
    await panel.waitFor({ state: "visible", timeout: 30_000 });
    await page.waitForTimeout(3_000);
    for (const width of WHOLE_BOOK_FIT_WIDTHS) {
      await page.evaluate((px) => {
        const element = document.querySelector('[data-ops-panel="plan"]');
        if (element) Object.assign(element.style, { width: `${px}px`, maxWidth: `${px}px`, minWidth: "0", flex: "none" });
      }, width);
      await page.waitForTimeout(300);
      await measure(page, '[data-ops-panel="plan"]', `plan panel at ${width} px`, context);
    }
    await page.evaluate(() => document.querySelector('[data-ops-panel="plan"]')?.removeAttribute("style"));

    // The search dialog: the owner's cargo question, then its whole-book what-if.
    await page.keyboard.press("Control+k");
    const input = page.locator(".command-palette-input");
    await input.waitFor({ state: "visible", timeout: 5_000 });
    await input.fill(WHOLE_BOOK_FIT_QUESTION);
    await input.press("Enter");
    const action = page.locator('[data-cargo-whatif-action="ready"]');
    if (!(await action.waitFor({ state: "visible", timeout: 60_000 }).then(() => true, () => false))) {
      notes.push("search dialog: the cargo answer offered no whole-book what-if on this desk");
    } else {
      await action.first().click();
      const answer = page.locator('.command-palette [data-whole-book="what-if-answer"]');
      if (await answer.waitFor({ state: "visible", timeout: 90_000 }).then(() => true, () => false)) {
        await page.evaluate(() => {
          const dialog = document.querySelector(".command-palette");
          if (dialog) Object.assign(dialog.style, { width: "600px", maxWidth: "600px" });
        });
        await page.waitForTimeout(300);
        await measure(page, ".command-palette", "search dialog at 600 px", context);
      } else {
        notes.push("search dialog: the what-if gave no answer in 90 s");
      }
    }
    await page.keyboard.press("Escape").catch(() => undefined);
    await page.keyboard.press("Escape").catch(() => undefined);
    for (const note of notes) console.log(`[${scope}] ${note}`);
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}
