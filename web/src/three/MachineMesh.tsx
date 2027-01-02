import { useFrame } from "@react-three/fiber";
import { useRef, useState } from "react";
import type * as THREE from "three";
import { getStateVisual } from "../lib/stateVisuals";
import type { M4VerdictStamp } from "../store/useTwinStore";
import type { MachineSnapshot } from "../types/contracts";
import { AgentBox } from "./AgentBox";
import { PALETTE } from "./cameraPresets";
import { MachineLabel } from "./MachineLabel";
import { StationGeometry } from "./StationGeometry";

interface MachineMeshProps {
  machine: MachineSnapshot;
  xPosition: number;
  selected: boolean;
  isBottleneck: boolean;
  isPendingCandidate: boolean;
  lastHeartbeatWallMs: number | undefined;
  m4Verdict: M4VerdictStamp | null;
  reducedMotion: boolean;
  onSelect: (machineId: string) => void;
}

export function MachineMesh({
  machine,
  xPosition,
  selected,
  isBottleneck,
  isPendingCandidate,
  lastHeartbeatWallMs,
  m4Verdict,
  reducedMotion,
  onSelect,
}: MachineMeshProps) {
  const [hovered, setHovered] = useState(false);
  const pusherRef = useRef<THREE.Mesh | null>(null);
  const ramRef = useRef<THREE.Mesh | null>(null);
  const spindleRef = useRef<THREE.Group | null>(null);
  const scanBarRef = useRef<THREE.Mesh | null>(null);
  const buffWheelRef = useRef<THREE.Mesh | null>(null);
  const beaconMatRef = useRef<THREE.MeshStandardMaterial | null>(null);
  const starvedRingRef = useRef<THREE.Mesh | null>(null);

  const isStale = Boolean(machine.stale || machine.state === "UNKNOWN");
  const visual = getStateVisual(machine.state, isStale);
  const isProducing = machine.state === "PRODUCING" && !isStale;
  const isDown = machine.state === "DOWN" && !isStale;
  const isBlocked = machine.state === "BLOCKED" && !isStale;
  const isStarved = machine.state === "STARVED" && !isStale;
  const isSetup = machine.state === "SETUP" && !isStale;
  const bodyColor = isStale ? PALETTE.creamDesat : visual.threeColorHex;

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (!reducedMotion && isProducing) {
      if (pusherRef.current) pusherRef.current.position.x = -0.35 + Math.sin(t * 2.8) * 0.28;
      if (ramRef.current) ramRef.current.position.y = 1.62 + Math.sin(t * 2.2) * 0.28;
      if (spindleRef.current) spindleRef.current.rotation.y += 0.08;
      if (scanBarRef.current) scanBarRef.current.position.y = 1.48 + Math.sin(t * 3.1) * 0.34;
      if (buffWheelRef.current) buffWheelRef.current.rotation.z -= 0.09;
    }
    if (beaconMatRef.current) {
      beaconMatRef.current.emissiveIntensity =
        isDown && !reducedMotion ? (Math.floor(t * 2.5) % 2 === 0 ? 1.4 : 0.15) : isDown ? 0.85 : 0;
    }
    if (starvedRingRef.current && isStarved && !reducedMotion) {
      const s = 1 + Math.sin(t * 2.0) * 0.06;
      starvedRingRef.current.scale.set(s, s, 1);
    }
  });

  return (
    <group
      position={[xPosition, 0, 0]}
      onClick={(e) => {
        e.stopPropagation();
        onSelect(machine.machine_id);
      }}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = "pointer";
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = "auto";
      }}
    >
      <mesh position={[0, 0.16, 0]} receiveShadow castShadow>
        <boxGeometry args={[1.9, 0.32, 1.9]} />
        <meshStandardMaterial
          color={selected ? PALETTE.cream : isStale ? PALETTE.creamDesat : PALETTE.indigo}
          roughness={0.68}
          metalness={0.18}
        />
      </mesh>
      <mesh position={[0, 0.34, 0]}>
        <boxGeometry args={[1.96, 0.08, 1.96]} />
        <meshStandardMaterial color={bodyColor} roughness={0.5} />
      </mesh>

      {(selected || hovered) && (
        <mesh position={[0, 0.025, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <ringGeometry args={[1.38, 1.5, 4]} />
          <meshBasicMaterial color={selected ? PALETTE.cream : PALETTE.sand} />
        </mesh>
      )}
      {isStarved && (
        <mesh ref={starvedRingRef} position={[0, 0.03, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <ringGeometry args={[1.22, 1.32, 32]} />
          <meshBasicMaterial color={PALETTE.sand} transparent opacity={0.85} />
        </mesh>
      )}
      {isBottleneck && (
        <group>
          <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}>
            <ringGeometry args={[1.55, 1.76, 48]} />
            <meshBasicMaterial color={PALETTE.terracotta} />
          </mesh>
          <mesh position={[0, 2.35, 0]}>
            <coneGeometry args={[1.65, 4.7, 32, 1, true]} />
            <meshBasicMaterial color={PALETTE.terracotta} transparent opacity={0.12} depthWrite={false} side={2} />
          </mesh>
        </group>
      )}
      {isPendingCandidate && !isBottleneck && (
        <group>
          {Array.from({ length: 12 }, (_, i) => {
            const ang = (i / 12) * Math.PI * 2;
            return (
              <mesh
                key={i}
                position={[Math.cos(ang) * 1.56, 0.03, Math.sin(ang) * 1.56]}
                rotation={[-Math.PI / 2, 0, -ang]}
              >
                <planeGeometry args={[0.14, 0.36]} />
                <meshBasicMaterial color={PALETTE.sand} />
              </mesh>
            );
          })}
        </group>
      )}

      <StationGeometry
        machineId={machine.machine_id}
        bodyColor={bodyColor}
        isProducing={isProducing}
        pusherRef={pusherRef}
        ramRef={ramRef}
        spindleRef={spindleRef}
        scanBarRef={scanBarRef}
        buffWheelRef={buffWheelRef}
      />

      {isBlocked && (
        <group>
          <mesh position={[0.92, 1.15, 0]} castShadow>
            <boxGeometry args={[0.12, 0.55, 1.2]} />
            <meshStandardMaterial color={PALETTE.terracotta} roughness={0.45} />
          </mesh>
          <mesh position={[0.55, 1.06, 0.3]} castShadow>
            <boxGeometry args={[0.28, 0.24, 0.28]} />
            <meshStandardMaterial color={PALETTE.cream} />
          </mesh>
          <mesh position={[0.55, 1.32, 0.3]} castShadow>
            <boxGeometry args={[0.28, 0.24, 0.28]} />
            <meshStandardMaterial color={PALETTE.terracotta} />
          </mesh>
        </group>
      )}
      {isSetup && (
        <mesh position={[-0.86, 1.32, 0.92]} rotation={[0, -0.78, 0]} castShadow>
          <boxGeometry args={[0.08, 1.1, 0.9]} />
          <meshStandardMaterial color={PALETTE.indigoPale} roughness={0.5} />
        </mesh>
      )}
      {isStale && (
        <mesh position={[0, 1.35, 0]}>
          <boxGeometry args={[1.95, 2.25, 1.85]} />
          <meshBasicMaterial color={PALETTE.cream} wireframe transparent opacity={0.75} />
        </mesh>
      )}

      <group position={[-0.65, 2.15, -0.6]}>
        <mesh position={[0, -0.25, 0]}>
          <cylinderGeometry args={[0.03, 0.03, 0.6, 8]} />
          <meshStandardMaterial color={PALETTE.indigoPale} />
        </mesh>
        <mesh>
          <cylinderGeometry args={[0.13, 0.13, 0.26, 12]} />
          <meshStandardMaterial
            ref={beaconMatRef}
            color={isDown ? PALETTE.terracottaDark : PALETTE.indigoMid}
            emissive={isDown ? PALETTE.terracotta : "#000000"}
            emissiveIntensity={0}
          />
        </mesh>
      </group>

      <AgentBox
        outboxDepth={machine.outbox_depth}
        stale={isStale}
        lastHeartbeatWallMs={lastHeartbeatWallMs}
        reducedMotion={reducedMotion}
      />
      <MachineLabel
        machine={machine}
        isStale={isStale}
        isBottleneck={isBottleneck}
        visual={visual}
        m4Verdict={m4Verdict}
        hovered={hovered}
      />
    </group>
  );
}
