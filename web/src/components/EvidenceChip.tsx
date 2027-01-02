import { Link2 } from "lucide-react";
import { useTwinStore } from "../store/useTwinStore";
import styles from "./EvidenceChip.module.css";

interface EvidenceChipProps {
  eventId: string;
  label?: string;
  compact?: boolean;
}

/**
 * Clickable event_id chip used anywhere in the console.
 * Clicking navigates to the Operational Evidence Graph and focuses that node.
 */
export function EvidenceChip({ eventId, label, compact = false }: EvidenceChipProps) {
  const jumpToEvidenceEvent = useTwinStore((s) => s.jumpToEvidenceEvent);

  return (
    <button
      type="button"
      className={`${styles.chip} ${compact ? styles.compact : ""}`}
      onClick={(e) => {
        e.stopPropagation();
        jumpToEvidenceEvent(eventId);
      }}
      title={`Open ${eventId} in Evidence Graph`}
    >
      <Link2 size={11} strokeWidth={2.2} aria-hidden="true" />
      <span className="mono">{label ?? eventId}</span>
    </button>
  );
}
