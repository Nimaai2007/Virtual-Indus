import type { RefObject } from "react";
import type * as THREE from "three";
import { PALETTE } from "./cameraPresets";

interface StationGeometryProps {
  machineId: string;
  bodyColor: string;
  isProducing: boolean;
  pusherRef: RefObject<THREE.Mesh | null>;
  ramRef: RefObject<THREE.Mesh | null>;
  spindleRef: RefObject<THREE.Group | null>;
  scanBarRef: RefObject<THREE.Mesh | null>;
  buffWheelRef: RefObject<THREE.Mesh | null>;
}

/**
 * Distinct procedural station silhouettes for M1–M5:
 * M1 blank feeder, M2 forming press, M3 machining core,
 * M4 inline gauge arch, M5 finishing wheel + output chute.
 */
export function StationGeometry({
  machineId,
  bodyColor,
  isProducing,
  pusherRef,
  ramRef,
  spindleRef,
  scanBarRef,
  buffWheelRef,
}: StationGeometryProps) {
  if (machineId === "M1") {
    return (
      <group>
        <mesh position={[-0.45, 1.32, 0]} castShadow receiveShadow>
          <boxGeometry args={[0.62, 1.9, 0.85]} />
          <meshStandardMaterial color={bodyColor} roughness={0.55} />
        </mesh>
        {[0.65, 0.9, 1.15, 1.4, 1.65].map((py) => (
          <mesh key={py} position={[-0.45, py, 0.38]} castShadow>
            <boxGeometry args={[0.42, 0.14, 0.18]} />
            <meshStandardMaterial color={PALETTE.cream} roughness={0.45} />
          </mesh>
        ))}
        <mesh position={[0.25, 0.68, 0]} castShadow receiveShadow>
          <boxGeometry args={[1.0, 0.6, 0.96]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
        </mesh>
        <mesh ref={pusherRef} position={[-0.25, 1.1, 0]} castShadow>
          <boxGeometry args={[0.56, 0.24, 0.5]} />
          <meshStandardMaterial color={PALETTE.sand} roughness={0.45} />
        </mesh>
      </group>
    );
  }

  if (machineId === "M2") {
    return (
      <group>
        <mesh position={[0, 0.66, 0]} castShadow receiveShadow>
          <boxGeometry args={[1.4, 0.56, 1.25]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
        </mesh>
        <mesh position={[-0.56, 1.56, 0]} castShadow>
          <boxGeometry args={[0.26, 1.9, 0.9]} />
          <meshStandardMaterial color={bodyColor} roughness={0.5} />
        </mesh>
        <mesh position={[0.56, 1.56, 0]} castShadow>
          <boxGeometry args={[0.26, 1.9, 0.9]} />
          <meshStandardMaterial color={bodyColor} roughness={0.5} />
        </mesh>
        <mesh position={[0, 2.52, 0]} castShadow>
          <boxGeometry args={[1.5, 0.38, 1.05]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.5} />
        </mesh>
        <mesh ref={ramRef} position={[0, 1.62, 0]} castShadow>
          <boxGeometry args={[0.78, 0.52, 0.72]} />
          <meshStandardMaterial color={PALETTE.sand} roughness={0.4} metalness={0.25} />
        </mesh>
      </group>
    );
  }

  if (machineId === "M3") {
    return (
      <group>
        <mesh position={[0, 1.15, -0.18]} castShadow receiveShadow>
          <boxGeometry args={[1.48, 1.62, 0.95]} />
          <meshStandardMaterial color={bodyColor} roughness={0.52} />
        </mesh>
        <mesh position={[0, 0.64, 0.25]} castShadow>
          <boxGeometry args={[1.28, 0.52, 0.62]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
        </mesh>
        <group ref={spindleRef} position={[0, 1.58, 0.22]}>
          <mesh position={[0, 0.25, 0]} castShadow>
            <cylinderGeometry args={[0.28, 0.28, 0.45, 16]} />
            <meshStandardMaterial color={PALETTE.cream} roughness={0.4} metalness={0.35} />
          </mesh>
          <mesh position={[0, -0.22, 0]} castShadow>
            <cylinderGeometry args={[0.07, 0.14, 0.52, 8]} />
            <meshStandardMaterial color={PALETTE.sand} roughness={0.35} metalness={0.45} />
          </mesh>
          <mesh position={[0, 0.25, 0.24]}>
            <boxGeometry args={[0.08, 0.34, 0.1]} />
            <meshStandardMaterial color={PALETTE.indigo} />
          </mesh>
        </group>
        <mesh position={[0, 2.08, -0.05]} castShadow>
          <boxGeometry args={[1.56, 0.22, 1.24]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
        </mesh>
      </group>
    );
  }

  if (machineId === "M4") {
    return (
      <group>
        <mesh position={[0, 0.66, 0]} castShadow receiveShadow>
          <boxGeometry args={[1.45, 0.56, 1.1]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
        </mesh>
        {(
          [
            [-0.45, -0.44],
            [0.45, -0.44],
            [-0.45, 0.44],
            [0.45, 0.44],
          ] as Array<[number, number]>
        ).map(([px, pz]) => (
          <mesh key={`${px}-${pz}`} position={[px, 1.5, pz]} castShadow>
            <boxGeometry args={[0.22, 1.55, 0.22]} />
            <meshStandardMaterial color={bodyColor} roughness={0.45} />
          </mesh>
        ))}
        <mesh position={[0, 2.26, 0]} castShadow>
          <boxGeometry args={[1.22, 0.22, 1.16]} />
          <meshStandardMaterial color={PALETTE.indigo} roughness={0.5} />
        </mesh>
        <mesh ref={scanBarRef} position={[0, 1.48, 0]}>
          <boxGeometry args={[0.88, 0.08, 0.72]} />
          <meshStandardMaterial
            color={PALETTE.sand}
            emissive={isProducing ? PALETTE.sand : "#000000"}
            emissiveIntensity={isProducing ? 0.35 : 0}
          />
        </mesh>
      </group>
    );
  }

  return (
    <group>
      <mesh position={[-0.1, 0.68, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.3, 0.6, 1.1]} />
        <meshStandardMaterial color={bodyColor} roughness={0.52} />
      </mesh>
      <mesh position={[-0.1, 1.42, -0.45]} castShadow>
        <boxGeometry args={[0.38, 1.05, 0.18]} />
        <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
      </mesh>
      <mesh position={[-0.1, 1.42, 0.45]} castShadow>
        <boxGeometry args={[0.38, 1.05, 0.18]} />
        <meshStandardMaterial color={PALETTE.indigo} roughness={0.6} />
      </mesh>
      <mesh ref={buffWheelRef} position={[-0.1, 1.52, 0]} rotation={[Math.PI / 2, 0, 0]} castShadow>
        <cylinderGeometry args={[0.52, 0.52, 0.64, 18]} />
        <meshStandardMaterial color={PALETTE.cream} roughness={0.65} />
      </mesh>
      <mesh position={[0.78, 0.74, 0]} rotation={[0, 0, -0.36]} castShadow receiveShadow>
        <boxGeometry args={[0.74, 0.1, 0.84]} />
        <meshStandardMaterial color={PALETTE.indigoPale} roughness={0.5} />
      </mesh>
    </group>
  );
}
