import { useFrame } from "@react-three/fiber";
import { useRef } from "react";
import type * as THREE from "three";
import { PALETTE } from "./lineLayout";

interface AgentBoxProps {
  outboxDepth: number | null | undefined;
  stale: boolean;
  lastHeartbeatWallMs: number | undefined;
  reducedMotion: boolean;
}

/**
 * Edge computer bolted to the front skirt of each machine.
 * Pulses its LED on real heartbeats, stacks outbox chips, and goes dark when stale.
 */
export function AgentBox({
  outboxDepth,
  stale,
  lastHeartbeatWallMs,
  reducedMotion,
}: AgentBoxProps) {
  const ledMatRef = useRef<THREE.MeshStandardMaterial | null>(null);

  useFrame(() => {
    const mat = ledMatRef.current;
    if (!mat) return;
    if (stale || !lastHeartbeatWallMs) {
      mat.emissiveIntensity = 0;
      return;
    }
    const elapsed = Date.now() - lastHeartbeatWallMs;
    if (reducedMotion) {
      mat.emissiveIntensity = elapsed < 3500 ? 0.45 : 0;
      return;
    }
    if (elapsed < 600) {
      const pulse = 1 - elapsed / 600;
      mat.emissiveIntensity = 0.25 + pulse * 1.1;
    } else if (elapsed < 3500) {
      mat.emissiveIntensity = 0.25;
    } else {
      mat.emissiveIntensity = 0;
    }
  });

  const depthCount = Math.max(0, Math.min(8, outboxDepth ?? 0));
  const chips = Array.from({ length: depthCount }, (_, i) => i);

  return (
    <group position={[0.65, 0.56, 1.08]}>
      {/* Enclosure housing */}
      <mesh castShadow receiveShadow>
        <boxGeometry args={[0.48, 0.44, 0.28]} />
        <meshStandardMaterial
          color={stale ? PALETTE.creamDesat : PALETTE.indigo}
          roughness={0.55}
          metalness={0.25}
        />
      </mesh>
      {/* Front faceplate */}
      <mesh position={[0, 0, 0.145]}>
        <boxGeometry args={[0.4, 0.34, 0.02]} />
        <meshStandardMaterial color={PALETTE.cream} roughness={0.75} />
      </mesh>
      {/* Antenna mast */}
      <mesh position={[0.14, 0.42, 0]} castShadow>
        <cylinderGeometry args={[0.022, 0.028, 0.42, 8]} />
        <meshStandardMaterial color={PALETTE.indigoPale} roughness={0.4} metalness={0.5} />
      </mesh>
      {/* Antenna tip */}
      <mesh position={[0.14, 0.65, 0]}>
        <sphereGeometry args={[0.04, 10, 10]} />
        <meshStandardMaterial
          color={stale ? PALETTE.creamDesat : PALETTE.sand}
          roughness={0.4}
        />
      </mesh>
      {/* Heartbeat status LED */}
      <mesh position={[-0.1, 0.08, 0.165]}>
        <sphereGeometry args={[0.042, 10, 10]} />
        <meshStandardMaterial
          ref={ledMatRef}
          color={stale ? PALETTE.creamDesat : PALETTE.sage}
          emissive={stale ? "#000000" : PALETTE.sage}
          emissiveIntensity={0}
          roughness={0.35}
        />
      </mesh>
      {/* Outbox depth stacked chips */}
      {chips.map((idx) => (
        <mesh key={idx} position={[-0.08, 0.27 + idx * 0.075, 0]} castShadow>
          <boxGeometry args={[0.24, 0.055, 0.2]} />
          <meshStandardMaterial
            color={depthCount >= 5 ? PALETTE.terracotta : PALETTE.sand}
            roughness={0.5}
          />
        </mesh>
      ))}
    </group>
  );
}
