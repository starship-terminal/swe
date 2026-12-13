// The rule that shares the room above the keyboard among the composer's parts (room.ts), with no DOM: what gives way,
// in which order, and when the area above the bar has to scroll. layout.mjs and webkit.swift check the result in
// browsers over a grid of sizes, keyboards and states.
import { describe, expect, it } from "vitest";

import { allot, BOX_CAP, BOX_CAP_REQUEST, type Measures } from "./room";

/** A phone with the keyboard down: a plan approval (text 160 px), an open tray (list 176 px), a draft of 3 lines. */
const base: Measures = { room: 700, fixed: 200, request: true, text: 300, textMin: 30, textCap: 160, box: 84, boxMin: 36, list: 400, listCap: 176, strip: 50, barRow: 0 };

describe("sharing the room above the keyboard", () => {
  it("gives every part its own cap when there is room", () => {
    expect(allot(base)).toEqual({ text: 160, box: 84, list: 176, squeezeList: false, hideStrip: false, compactBar: false, overflow: false });
  });

  it("takes from the open tray's list first", () => {
    // 560 - 200 fixed - 50 strip = 310: the box (84) and the text (160) keep theirs, and the list gets the 66 left.
    const got = allot({ ...base, room: 560 });
    expect(got).toMatchObject({ text: 160, box: 84, list: 66, squeezeList: false });
  });

  it("shows the list as closed when what is left for it is less than a row", () => {
    const got = allot({ ...base, room: 520 });
    expect(got).toMatchObject({ text: 160, box: 84, list: 0, squeezeList: true, hideStrip: false });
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

  it("puts the bar back on one row on a phone before anything scrolls", () => {
    const phone = { ...base, barRow: 40 };
    expect(allot({ ...phone, room: 266 })).toMatchObject({ hideStrip: true, compactBar: false, overflow: false });
    expect(allot({ ...phone, room: 250 })).toMatchObject({ hideStrip: true, compactBar: true, overflow: false });
  });

  it("scrolls the area above the bar when even the least of everything does not fit", () => {
    expect(allot({ ...base, room: 200 })).toMatchObject({ text: 30, box: 36, overflow: true });
    expect(allot({ ...base, barRow: 40, room: 180 })).toMatchObject({ compactBar: true, overflow: true });
  });

  it("caps the box lower while a request waits, so the answers keep their room", () => {
    expect(allot({ ...base, box: 400 }).box).toBe(BOX_CAP_REQUEST);
    expect(allot({ ...base, box: 400, request: false }).box).toBe(BOX_CAP);
  });

  it("keeps an open queue editor's room, and never hides the strip over it", () => {
    const editing = { ...base, editing: true, list: 200, listCap: 288 };
    // The room where a plain list is squeezed and the strip hidden: the editor keeps 120 px and the strip stays.
    const got = allot({ ...editing, room: 315 });
    expect(got).toMatchObject({ squeezeList: false, hideStrip: false });
    expect(got.list).toBeGreaterThanOrEqual(120);
    // Shorter still: the area above the bar scrolls (rule D) rather than the editor going.
    expect(allot({ ...editing, room: 250 })).toMatchObject({ list: 120, squeezeList: false, hideStrip: false, overflow: true });
  });

  it("keeps one whole choice of a question as the text's least", () => {
    expect(allot({ ...base, textMin: 70, room: 300 })).toMatchObject({ text: 70, overflow: true });
    expect(allot({ ...base, textMin: 70, room: 360 })).toMatchObject({ text: 70, box: 40, overflow: false });
  });
});
