import { Camera, Crosshair } from "lucide-react";
import { CAMERA_PRESETS, type CameraPreset } from "../../three/cameraPresets";
import { useTwinStore } from "../../store/useTwinStore";
import styles from "./CameraToolbar.module.css";

interface CameraToolbarProps {
  activePresetId: string;
  onSelectPreset: (preset: CameraPreset) => void;
}

export function CameraToolbar({ activePresetId, onSelectPreset }: CameraToolbarProps) {
  const bottleneck = useTwinStore((s) =>
    s.replay.active && s.replay.bottleneck ? s.replay.bottleneck : s.bottleneck
  );

  const bnLabel = !bottleneck
    ? "—"
    : bottleneck.status === "no_verdict" || !bottleneck.reported_bottleneck_machine_id
      ? "NO VERDICT"
      : bottleneck.reported_bottleneck_machine_id;

  const agreementLabel = !bottleneck
    ? "—"
    : bottleneck.agreement === true
      ? "Methods Agree"
      : bottleneck.agreement === false
        ? "Methods Disagree"
        : "Partial / No Agreement";

  return (
    <div className={styles.bar}>
      <div className={styles.presets} role="group" aria-label="Camera presets">
        <Camera size={14} strokeWidth={2.2} aria-hidden="true" className={styles.icon} />
        {CAMERA_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            className={`${styles.presetBtn} ${activePresetId === preset.id ? styles.active : ""}`}
            onClick={() => onSelectPreset(preset)}
          >
            {preset.label}
          </button>
        ))}
      </div>

      <div className={styles.verdict} aria-label="Bottleneck verdict">
        <Crosshair size={14} strokeWidth={2.2} aria-hidden="true" />
        <span className={styles.verdictText}>
          Bottleneck:{" "}
          <strong className={bnLabel === "NO VERDICT" ? styles.noVerdict : styles.bnId}>
            {bnLabel}
          </strong>
        </span>
        {bottleneck?.pending_candidate_machine_id && (
          <span className={styles.pending}>
            Pending → {bottleneck.pending_candidate_machine_id} (
            {Math.round((bottleneck.persistence_ms ?? 30000) / 1000)}s)
          </span>
        )}
        <span className={styles.agreement}>{agreementLabel}</span>
      </div>
    </div>
  );
}
