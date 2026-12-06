// What a change means while a reply is being written, in the words G34's table gives. The selector says which
// (`midTurn`, `changedThisTurn`, `fromNextMessage`); this only words it.
import type { OptionView } from "../../core";

/** One sentence, or null when no turn is open. A change already made this turn is worded by when it takes hold. */
export function turnNote(view: OptionView, turnOpen: boolean): string | null {
  if (!turnOpen) return null;
  if (view.fromNextMessage) return "From your next message.";
  if (view.midTurn === "reply_finishes" && view.changedThisTurn) return "After the current reply.";
  switch (view.midTurn) {
    case "next_turn":
      return "Applies to the next turn.";
    case "reply_finishes":
      return "The current reply finishes first.";
    case "unverified":
      return "Sent now; its effect on the current reply is not known.";
  }
}
