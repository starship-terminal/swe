// How the composer shares the room between the top of the view and the keyboard (or the home indicator) when it is short.
//
// One rule, in this order of protection:
//   A. Everything the composer draws fits in that room; the bar's control row is never under the keyboard.
//   B. A waiting request's answers row never shrinks, then its heading (both are in `fixed`).
//   C. What gives way, first to last: the open tray's list (down to nothing: the tray then shows as closed), the
//      request's text (down to about one line, or one whole choice), the message box (from its cap down to one line;
//      its cap is lower while a request waits), then the tray's strip (hidden behind a count in the request's heading).
//   D. Whatever still does not fit scrolls: the area above the bar is a scroll area anchored at its bottom by layout
//      (column-reverse), so nothing is ever both off the screen and out of reach.
//
// `allot` is the arithmetic, with no DOM; `Composer.tsx` measures and applies it.

export interface Measures {
  /** The height the composer may use: from the top of the view's host to the keyboard or the home indicator. */
  room: number;
  /** Everything that does not give way: the bar's control row and padding, the gaps, notes, the dock's heading, answers and padding, menus. */
  fixed: number;
  /** Whether a request waits (its text is drawn, and the box's cap is lower). */
  request: boolean;
  /** The request text's own height, and the least it may give: one line, or one whole choice. Zero with no request. */
  text: number;
  textMin: number;
  /** The text's cap when the room is not short (10 rem, 12 for a plan on a wide view). */
  textCap: number;
  /** The message box's own height (its content), and one line of it. */
  box: number;
  boxMin: number;
  /** The open tray's list's own height; zero when the tray is closed or has no list. */
  list: number;
  /** The list's cap when the room is not short. */
  listCap: number;
  /** A queued message is being edited in the list: the list keeps room for its editor and the strip is never hidden. */
  editing?: boolean;
  /** The tray's strip with its gap, when there is a tray; zero when there is none. */
  strip: number;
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

/** The box's cap while nothing waits, and while a request does (four lines: the answers need the room more). */
export const BOX_CAP = 200;
export const BOX_CAP_REQUEST = 120;
/** Below this the open list is not worth drawing: it shows as closed. */
export const LIST_MIN = 44;
/** What an open editor in the list keeps: its box (4 rem) and its Save and Cancel row, with the list's padding. */
export const EDITOR_MIN = 120;

export function allot(m: Measures): Allotment {
  const two = share(m);
  // Past every give of rule C, on a phone, the bar's second row goes: the box back beside its buttons.
  if (!two.overflow || m.barRow <= 0) return { ...two, compactBar: false };
  return { ...share({ ...m, fixed: m.fixed - m.barRow }), compactBar: true };
}

function share(m: Measures): Omit<Allotment, "compactBar"> {
  const boxCap = Math.max(m.boxMin, m.request ? BOX_CAP_REQUEST : BOX_CAP);
  const boxWant = Math.max(m.boxMin, Math.min(m.box, boxCap));
  const textWant = m.request ? Math.min(m.text, m.textCap) : 0;
  const textMin = m.request ? Math.min(m.textMin, textWant) : 0;
  // An editor open in the list keeps its room (its box and its Save and Cancel), whatever else gives way.
  const listMin = m.editing === true ? Math.min(m.list, m.listCap, EDITOR_MIN) : 0;
  let left = m.room - m.fixed - listMin;
  // The least of everything: one line of the box, the text's least, and the strip (it is given up first, and only for a request).
  let strip = m.strip;
  let hideStrip = false;
  if (m.request && m.editing !== true && strip > 0 && left < strip + textMin + m.boxMin) {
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
  const squeezeList = m.editing !== true && m.list > 0 && listGot < Math.min(LIST_MIN, m.list);
  return { text, box, list: squeezeList ? 0 : listGot, squeezeList, hideStrip, overflow };
}
