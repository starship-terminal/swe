import { useOtherDevice } from "./directory";

/** "Sent from iPhone": under a message another device sent. Nothing for this device's own, or when the list has not said. */
export function SentFrom({ by, className }: { by: string | undefined; className?: string }) {
  const name = useOtherDevice(by);
  if (name === null) return null;
  return (
    <p className={className ?? "text-xs text-muted"} data-device-caption="sent">
      Sent from {name}
    </p>
  );
}
