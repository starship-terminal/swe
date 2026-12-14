// The rule that shares the room above the keyboard among the composer's parts (room.ts), with no DOM: what gives way,
// in which order, and when the area above the bar has to scroll. layout.mjs and webkit.swift check the result in
// browsers over a grid of sizes, keyboards, root fonts and states.
import { describe, expect, it } from "vitest";

import { allot, BOX_CAP_REM, BOX_CAP_REQUEST_REM, type Measures } from "./room";

/** A phone with the keyboard down: a plan approval (text 160 px), an open tray (list 176 px), a draft of 3 lines. */
const base: Measures = {
  room: 700,
  fixed: 200,
  request: true,
  text: 300,
  textMin: 30,
  textFloor: 0,
  textCap: 160,
  box: 84,
  boxMin: 36,
  list: 400,
  listCap: 176,
  listRow: 44,
  listMin: 0,
  strip: 50,
  stripLocked: false,
  barRow: 0,
};

describe("sharing the room above the keyboard", () => {
  it("gives every part its own cap when there is room", () => {
    expect(allot(base)).toEqual({ text: 160, box: 84, list: 176, squeezeList: false, hideStrip: false, compactBar: false, overflow: false });
  });

  it("takes from the open tray's list first", () => {
    // 560 - 200 fixed - 50 strip = 310: the box (84) and the text (160) keep theirs, and the list gets the 66 left.
    expect(allot({ ...base, room: 560 })).toMatchObject({ text: 160, box: 84, list: 66, squeezeList: false });
  });

  it("shows the list as closed when what is left for it is less than a row", () => {
    expect(allot({ ...base, room: 520 })).toMatchObject({ text: 160, box: 84, list: 0, squeezeList: true, hideStrip: false });
  });

  it("then shrinks the request's text, down to about a line", () => {
    expect(allot({ ...base, room: 430 })).toMatchObject({ text: 96, box: 84, squeezeList: true });
    expect(allot({ ...base, room: 370 })).toMatchObject({ text: 36, box: 84 });
    expect(allot({ ...base, room: 340 }).text).toBe(30);
  });

  it("then the message box, down to one line", () => {
    expect(allot({ ...base, room: 330 })).toMatchObject({ text: 30, box: 50, hideStrip: false, overflow: false });
    expect(allot({ ...base, room: 316 })).toMatchObject({ text: 30, box: 36, hideStrip: false, overflow: false });
  });

  it("then hides the tray's strip, while a request waits", () => {
    expect(allot({ ...base, room: 315 })).toMatchObject({ text: 31, box: 84, hideStrip: true, overflow: false });
    // With no request the strip is all the tray has: it stays.
    expect(allot({ ...base, request: false, room: 250 }).hideStrip).toBe(false);
  });

  it("never hides the strip of a tray that holds words being written", () => {
    expect(allot({ ...base, room: 315, stripLocked: true })).toMatchObject({ hideStrip: false });
  });

  it("puts the bar back on one row on a phone before the request's prose goes", () => {
    const phone = { ...base, barRow: 40 };
    expect(allot({ ...phone, room: 266 })).toMatchObject({ hideStrip: true, compactBar: false, overflow: false });
    expect(allot({ ...phone, room: 250 })).toMatchObject({ hideStrip: true, compactBar: true, overflow: false, text: 30, box: 60 });
  });

  it("then gives up the request's prose, so its heading and answers stay together in view", () => {
    // 196 - 160 (fixed less the bar's second row) leaves 36: the box's line, and no prose.
    expect(allot({ ...base, barRow: 40, room: 196 })).toMatchObject({ compactBar: true, text: 0, box: 36, overflow: false });
  });

  it("scrolls the area above the bar when even that does not fit", () => {
    expect(allot({ ...base, room: 200 })).toMatchObject({ box: 36, overflow: true });
    expect(allot({ ...base, barRow: 40, room: 180 })).toMatchObject({ compactBar: true, overflow: true });
  });

  it("caps the box lower while a request waits, so the answers keep their room", () => {
    expect(allot({ ...base, box: 400 }).box).toBe(BOX_CAP_REQUEST_REM * 16);
    expect(allot({ ...base, box: 400, request: false }).box).toBe(BOX_CAP_REM * 16);
    // In rem: a 20 px root font raises the caps with the text.
    expect(allot({ ...base, box: 400, request: false }, 20).box).toBe(BOX_CAP_REM * 20);
  });

  it("keeps one whole choice of a question, however short the room", () => {
    const question = { ...base, textMin: 70, textFloor: 70 };
    expect(allot({ ...question, room: 360 })).toMatchObject({ text: 70, box: 40, overflow: false });
    expect(allot({ ...question, room: 300 })).toMatchObject({ text: 70, overflow: true });
    expect(allot({ ...question, barRow: 40, room: 200 }).text).toBe(70);
  });
});

describe("a queued message open in its editor", () => {
  // The editor's row: its box (4 rem) and its Save and Cancel, 130 px; the list holds three rows (200 px).
  const editing: Measures = { ...base, list: 200, listCap: 288, listMin: 130, stripLocked: true };

  it("keeps its row whole, and the request's text gives way before it", () => {
    // The room where a plain list is squeezed to nothing and its strip hidden.
    const got = allot({ ...editing, room: 315 });
    expect(got).toMatchObject({ squeezeList: false, hideStrip: false });
    expect(got.list).toBeGreaterThanOrEqual(130);
    expect(got.text).toBeLessThan(base.textCap);
  });

  it("keeps its row when the keyboard rises after Edit was pressed", () => {
    const down = allot({ ...editing, room: 600 });
    const up = allot({ ...editing, room: 600 - 336 });
    expect(down.list).toBeGreaterThanOrEqual(130);
    expect(up).toMatchObject({ squeezeList: false, hideStrip: false });
    expect(up.list).toBe(130);
  });

  it("lets the area above the bar scroll rather than losing the row, when even that does not fit", () => {
    expect(allot({ ...editing, room: 250 })).toMatchObject({ list: 130, squeezeList: false, hideStrip: false, overflow: true });
  });
});
