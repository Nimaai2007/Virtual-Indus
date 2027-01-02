import type { BufferSnapshot } from "../types/contracts";
import styles from "./BufferTank.module.css";

interface BufferTankProps {
  buffer: BufferSnapshot;
  compact?: boolean;
  testId?: string;
}

/**
 * Buffer "tank" visualization displaying exact integer slots (`level` of `capacity`).
 */
export function BufferTank({ buffer, compact = false, testId }: BufferTankProps) {
  const cap = Math.max(1, buffer.capacity);
  const clampedLevel = Math.max(0, Math.min(cap, buffer.level));
  const isFull = clampedLevel >= cap;
  const isEmpty = clampedLevel === 0;
  const slots = Array.from({ length: cap }, (_, i) => cap - 1 - i); // top-down fill

  return (
    <div
      className={`${styles.tank} ${compact ? styles.compact : ""} ${isFull ? styles.full : ""} ${isEmpty ? styles.empty : ""}`}
      data-testid={testId}
      title={`${buffer.buffer_id}: ${buffer.level}/${buffer.capacity}${buffer.inconsistent ? " (inconsistent)" : ""}`}
    >
      <div className={styles.header}>
        <span className={styles.id}>{buffer.buffer_id}</span>
        {buffer.inconsistent && <span className={styles.flag}>!</span>}
      </div>
      <div className={styles.chamber} aria-hidden="true">
        {slots.map((slotIndex) => {
          const filled = slotIndex < clampedLevel;
          return (
            <span
              key={slotIndex}
              className={`${styles.slot} ${filled ? styles.filled : ""} ${filled && isFull ? styles.slotFull : ""}`}
            />
          );
        })}
      </div>
      <span className={`${styles.readout} mono`}>
        {buffer.level}/{buffer.capacity}
      </span>
    </div>
  );
}
