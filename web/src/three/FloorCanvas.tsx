import { Canvas } from "@react-three/fiber";
import { Component, type ReactNode, useEffect, useState } from "react";
import type { CameraPreset } from "./lineLayout";
import { FloorScene } from "./FloorScene";
import styles from "./FloorCanvas.module.css";

interface FloorCanvasProps {
  activePreset: CameraPreset | null;
  presetVersion: number;
  fallback: ReactNode;
}

class CanvasErrorBoundary extends Component<
  { fallback: ReactNode; children: ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };

  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback;
    }
    return this.props.children;
  }
}

function isWebGLAvailable(): boolean {
  if (typeof window === "undefined") return false;
  try {
    const canvas = document.createElement("canvas");
    return Boolean(
      window.WebGLRenderingContext &&
        (canvas.getContext("webgl2") || canvas.getContext("webgl"))
    );
  } catch {
    return false;
  }
}

export default function FloorCanvas({
  activePreset,
  presetVersion,
  fallback,
}: FloorCanvasProps) {
  const [webglOk, setWebglOk] = useState<boolean>(() => isWebGLAvailable());
  const [pageVisible, setPageVisible] = useState<boolean>(() =>
    typeof document === "undefined" ? true : !document.hidden
  );
  const [reducedMotion, setReducedMotion] = useState<boolean>(() =>
    typeof window === "undefined"
      ? false
      : window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false
  );

  useEffect(() => {
    const onVisibility = () => setPageVisible(!document.hidden);
    document.addEventListener("visibilitychange", onVisibility);

    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    const onMotion = () => setReducedMotion(Boolean(mq?.matches));
    mq?.addEventListener?.("change", onMotion);

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      mq?.removeEventListener?.("change", onMotion);
    };
  }, []);

  if (!webglOk) {
    return (
      <div className={styles.fallbackWrap} role="status">
        <div className={styles.fallbackHeader}>
          3D floor unavailable (WebGL disabled) — showing DOM production line fallback.
        </div>
        {fallback}
      </div>
    );
  }

  return (
    <CanvasErrorBoundary fallback={fallback}>
      <div className={styles.stage} data-testid="three-floor-stage">
        <Canvas
          shadows
          dpr={[1, 2]}
          frameloop={pageVisible ? "always" : "never"}
          camera={{ position: [0.5, 9.6, 15.2], fov: 32, near: 0.1, far: 120 }}
          gl={{ antialias: true, powerPreference: "high-performance" }}
          onCreated={({ gl }) => {
            const onLost = (e: Event) => {
              e.preventDefault();
              setWebglOk(false);
            };
            gl.domElement.addEventListener("webglcontextlost", onLost, false);
          }}
        >
          <FloorScene
            activePreset={activePreset}
            presetVersion={presetVersion}
            reducedMotion={reducedMotion}
          />
        </Canvas>
      </div>
    </CanvasErrorBoundary>
  );
}
