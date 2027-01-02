import { lazy, Suspense, useEffect, useState } from "react";
import { PanelState } from "../../components/PanelState";
import { CAMERA_PRESETS, type CameraPreset } from "../../three/cameraPresets";
import { useTwinStore } from "../../store/useTwinStore";
import { CameraToolbar } from "./CameraToolbar";
import { MachineDomList } from "./MachineDomList";
import { MachineInspector } from "./MachineInspector";
import { TimeScrubber } from "./TimeScrubber";
import styles from "./LiveFloorTab.module.css";

const LazyFloorCanvas = lazy(() => import("../../three/FloorCanvas"));

export function LiveFloorTab() {
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const [activePreset, setActivePreset] = useState<CameraPreset>(CAMERA_PRESETS[0]);
  const [presetVersion, setPresetVersion] = useState(0);

  // Sync camera preset when operator selects a station from the ribbon or another tab.
  useEffect(() => {
    if (!selectedMachineId) return;
    const match = CAMERA_PRESETS.find((p) => p.id === selectedMachineId);
    if (match) {
      setActivePreset(match);
      setPresetVersion((v) => v + 1);
    }
  }, [selectedMachineId]);

  function handlePreset(preset: CameraPreset) {
    setActivePreset(preset);
    setPresetVersion((v) => v + 1);
  }

  return (
    <div className={styles.layout}>
      <div className={styles.mainCol}>
        <section className={styles.stageCard} aria-label="Interactive 3D production floor">
          <CameraToolbar
            activePresetId={activePreset.id}
            onSelectPreset={handlePreset}
          />
          <div className={styles.canvasArea}>
            <Suspense
              fallback={
                <div className={styles.suspenseBox}>
                  <PanelState
                    kind="loading"
                    title="Loading 3D production floor…"
                    detail="Procedural stations M1–M5 and conveyor buffers B1–B4."
                  />
                </div>
              }
            >
              <LazyFloorCanvas
                activePreset={activePreset}
                presetVersion={presetVersion}
                fallback={<MachineDomList />}
              />
            </Suspense>
          </div>
          <TimeScrubber />
        </section>

        <section className={styles.domSection} aria-label="Station telemetry summary">
          <div className={styles.domHeader}>
            <h2>Serial line stations</h2>
            <span className={styles.caption}>
              Accessible DOM mirror &amp; WebGL fallback. Placeholder station roles from config/line.yaml.
            </span>
          </div>
          <MachineDomList />
        </section>
      </div>

      <MachineInspector />
    </div>
  );
}
