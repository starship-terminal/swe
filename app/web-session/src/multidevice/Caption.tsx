import { useDeviceWords } from "./directory";

/** "Sent from iPhone": under a message another device sent. Nothing for this device's own, or when the list has not said. */
export function SentFrom({ by, className }: { by: string | undefined; className?: string }) {
  const words = useDeviceWords(by);
  if (words === null) return null;
  return (
    <p className={className ?? "text-xs text-muted"} data-device-caption="sent">
      Sent {words.from}
    </p>
  );
}
