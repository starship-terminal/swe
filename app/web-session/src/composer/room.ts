// How the composer shares the room between the top of the view and the keyboard (or the home indicator) when it is short.
//
// One rule, in this order of protection:
//   A. Everything the composer draws fits in that room; the bar's control row is never under the keyboard.
//   B. A waiting request's answers row never shrinks, then its heading (both are in `fixed`). A queued message open in its
//      editor keeps its row whole too (`listMin`): the person is typing into it.
//   C. What gives way, first to last: the open tray's list (down to nothing: the tray then shows as closed), the
//      request's text (down to about one line, or one whole choice), the message box (from its cap down to one line;
//      its cap is lower while a request waits), the tray's strip (hidden behind a count in the request's heading, unless
//      the tray holds words being edited), on a phone the bar's second row, and last the request's prose (a question's
//      choices are answers: one whole choice stays).
//   D. Whatever still does not fit scrolls: the area above the bar is a scroll area anchored at its bottom by layout
//      (column-reverse), so nothing is ever both off the screen and out of reach.
//
// `allot` is the arithmetic, with no DOM; `Composer.tsx` measures every size it uses (nothing assumes a 16 px root font).

export interface Measures {
  /** The height the composer may use: from the top of the view's host to the keyboard or the home indicator. */
  room: number;
  /** Everything that does not give way: the bar's control row and padding, the gaps, notes, the dock's heading, answers and padding, menus. */
  fixed: number;
  /** Whether a request waits (its text is drawn, and the box's cap is lower). */
  request: boolean;
  /** The request text's own height; zero with no request. */
  text: number;
  /** The least the text gives before the box does: about one line, or one whole choice. */
  textMin: number;
  /** The least it gives at all, once everything else has: nothing for prose, one whole choice for a question. */
  textFloor: number;
  /** The text's cap when the room is not short (10 rem, 12 for a plan on a wide view). */
  textCap: number;
  /** The message box's own height (its content), and one line of it. */
  box: number;
  boxMin: number;
  /** The open tray's list's own height; zero when the tray is closed or has no list. */
  list: number;
  /** The list's cap when the room is not short. */
  listCap: number;
  /** The least the open list is worth drawing (about a row); below it the list shows as closed. */
  listRow: number;
  /** What the list keeps whatever else gives way: the row being edited, whole; zero when nothing is being edited. */
  listMin: number;
  /** The tray's strip with its gap, when there is a tray; zero when there is none. */
  strip: number;
  /** The tray holds words being written (an editor open, an unsaved edit): its strip is never hidden. */
  stripLocked: boolean;
  /** What the bar's second row costs (a phone: the box on a row of its own), included in `fixed`; zero on a wide view. */
  barRow: number;
}

export interface Allotment {
  /** The heights the parts may take (their CSS max-height). */
  text: number;
  box: number;
  list: number;
  /** The open list has no room: the tray shows as closed (its rows out of the tab order). */
  squeezeList: boolean;
  /** The strip has no room either: it is hidden behind a count in the request's heading. */
  hideStrip: boolean;
  /** Even the least of every part does not fit with the bar on two rows: the bar goes back to one row (a phone). */
  compactBar: boolean;
  /** Even the least of every part does not fit: the area above the bar scrolls (D). */
  overflow: boolean;
}

/** The box's cap while nothing waits, and while a request does (four lines: the answers need the room more), in rem. */
export const BOX_CAP_REM = 12.5;
export const BOX_CAP_REQUEST_REM = 7.5;

export function allot(m: Measures, rem = 16): Allotment {
  const two = share(m, rem);
  if (!two.overflow) return { ...two, compactBar: false };
  // Past every give of rule C, on a phone, the bar's second row goes: the box back beside its buttons.
  const one = m.barRow > 0 ? { ...m, fixed: m.fixed - m.barRow } : m;
  const compact = m.barRow > 0 ? share(one, rem) : two;
  if (!compact.overflow || m.textFloor >= m.textMin) return { ...compact, compactBar: m.barRow > 0 };
  // Then the request's prose, all of it: the heading and the answers stay together in view.
  return { ...share({ ...one, textMin: m.textFloor }, rem), compactBar: m.barRow > 0 };
}

function share(m: Measures, rem: number): Omit<Allotment, "compactBar"> {
  const boxCap = Math.max(m.boxMin, (m.request ? BOX_CAP_REQUEST_REM : BOX_CAP_REM) * rem);
  const boxWant = Math.max(m.boxMin, Math.min(m.box, boxCap));
  const textWant = m.request ? Math.min(m.text, m.textCap) : 0;
  const textMin = m.request ? Math.min(m.textMin, textWant) : 0;
  // A row open in its editor keeps its room, whatever else gives way.
  const listMin = Math.min(m.listMin, m.list, m.listCap);
  let left = m.room - m.fixed - listMin;
  // The least of everything: one line of the box, the text's least, and the strip (it is given up first, and only for a request).
  let strip = m.strip;
  let hideStrip = false;
  if (m.request && !m.stripLocked && strip > 0 && left < strip + textMin + m.boxMin) {
    hideStrip = true;
    strip = 0;
  }
  left -= strip;
  const overflow = left < textMin + m.boxMin;
  // The box before the text grows past its least (the text gives way first), the text before the list.
  const box = Math.max(m.boxMin, Math.min(boxWant, left - textMin));
  left -= box;
  const text = m.request ? Math.max(textMin, Math.min(textWant, left)) : 0;
  left -= text;
  const listGot = listMin + Math.max(0, Math.min(m.list - listMin, m.listCap - listMin, left));
  const squeezeList = listMin === 0 && m.list > 0 && listGot < Math.min(m.listRow, m.list);
  return { text, box, list: squeezeList ? 0 : listGot, squeezeList, hideStrip, overflow };
}
