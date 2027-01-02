import { Grid, OrbitControls } from "@react-three/drei";
import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import type { ComponentRef } from "react";
import * as THREE from "three";
import { useTwinStore } from "../store/useTwinStore";
import { BufferConveyor } from "./BufferConveyor";
import { type CameraPreset, getMachineX, PALETTE } from "./lineLayout";
import { MachineMesh } from "./MachineMesh";
import { TwinCoreHub } from "./TwinCoreHub";

interface FloorSceneProps {
  activePreset: CameraPreset | null;
  presetVersion: number;
  reducedMotion: boolean;
}

export function FloorScene({ activePreset, presetVersion, reducedMotion }: FloorSceneProps) {
  const liveState = useTwinStore((s) => s.lineState);
  const replay = useTwinStore((s) => s.replay);
  const bottleneck = useTwinStore((s) =>
    s.replay.active && s.replay.bottleneck ? s.replay.bottleneck : s.bottleneck
  );
  const selectedMachineId = useTwinStore((s) => s.selectedMachineId);
  const setSelectedMachineId = useTwinStore((s) => s.setSelectedMachineId);
  const lastHbMap = useTwinStore((s) => s.lastHeartbeatWallByMachine);
  const m4Verdict = useTwinStore((s) => s.lastM4Verdict);
  const packets = useTwinStore((s) => s.packets);

  const lineState = replay.active && replay.lineState ? replay.lineState : liveState;
  const controlsRef = useRef<ComponentRef<typeof OrbitControls> | null>(null);
  const { camera } = useThree();

  const desiredPos = useRef<THREE.Vector3 | null>(null);
  const desiredTarget = useRef<THREE.Vector3 | null>(null);

  useEffect(() => {
    if (!activePreset) return;
    desiredPos.current = new THREE.Vector3(...activePreset.position);
    desiredTarget.current = new THREE.Vector3(...activePreset.target);
    if (reducedMotion && controlsRef.current) {
      camera.position.copy(desiredPos.current);
      controlsRef.current.target.copy(desiredTarget.current);
      controlsRef.current.update();
      desiredPos.current = null;
      desiredTarget.current = null;
    }
  }, [activePreset, presetVersion, camera, reducedMotion]);

  useFrame(() => {
    if (!desiredPos.current || !desiredTarget.current || !controlsRef.current) return;
    camera.position.lerp(desiredPos.current, 0.12);
    controlsRef.current.target.lerp(desiredTarget.current, 0.12);
    controlsRef.current.update();
    if (
      camera.position.distanceTo(desiredPos.current) < 0.04 &&
      controlsRef.current.target.distanceTo(desiredTarget.current) < 0.04
    ) {
      desiredPos.current = null;
      desiredTarget.current = null;
    }
  });

  const machinePositions = useMemo(() => {
    const map = new Map<string, number>();
    (lineState?.machines ?? []).forEach((m, idx) => {
      map.set(m.machine_id, getMachineX(m.machine_id, idx));
    });
    return map;
  }, [lineState?.machines]);

  const reportedBn =
    bottleneck?.status === "verdict" ? bottleneck.reported_bottleneck_machine_id : null;
  const pendingBn = bottleneck?.pending_candidate_machine_id ?? null;

  return (
    <>
      <color attach="background" args={[PALETTE.indigoDeep]} />
      <fog attach="fog" args={[PALETTE.indigoDeep, 26, 48]} />

      <ambientLight intensity={0.78} color={PALETTE.cream} />
      <directionalLight
        position={[10, 16, 12]}
        intensity={1.15}
        color={PALETTE.cream}
        castShadow
        shadow-mapSize-width={1024}
        shadow-mapSize-height={1024}
        shadow-camera-left={-13}
        shadow-camera-right={13}
        shadow-camera-top={8}
        shadow-camera-bottom={-8}
      />
      <directionalLight position={[-10, 8, -8]} intensity={0.38} color={PALETTE.indigoPale} />

      {/* Floor plane + architectural drafting grid */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.01, 0]} receiveShadow>
        <planeGeometry args={[60, 40]} />
        <meshStandardMaterial color="#343750" roughness={0.95} />
      </mesh>
      <Grid
        position={[0, 0.005, 0]}
        args={[40, 26]}
        cellSize={1}
        cellThickness={0.5}
        cellColor="#4f5375"
        sectionSize={4}
        sectionThickness={1}
        sectionColor="#6e7296"
        fadeDistance={34}
        fadeStrength={1}
      />

      {/* Production line machines */}
      {(lineState?.machines ?? []).map((machine, idx) => (
        <MachineMesh
          key={machine.machine_id}
          machine={machine}
          xPosition={machinePositions.get(machine.machine_id) ?? getMachineX(machine.machine_id, idx)}
          selected={selectedMachineId === machine.machine_id}
          isBottleneck={reportedBn === machine.machine_id}
          isPendingCandidate={pendingBn === machine.machine_id}
          lastHeartbeatWallMs={lastHbMap[machine.machine_id]}
          m4Verdict={m4Verdict}
          reducedMotion={reducedMotion}
          onSelect={(mid) => setSelectedMachineId(mid)}
        />
      ))}

      {/* Serial conveyor buffers */}
      {(lineState?.buffers ?? []).map((buf) => {
        const upX = machinePositions.get(buf.upstream_machine_id);
        const downX = machinePositions.get(buf.downstream_machine_id);
        if (upX === undefined || downX === undefined) return null;
        return (
          <BufferConveyor
            key={buf.buffer_id}
            buffer={buf}
            xPosition={(upX + downX) / 2}
          />
        );
      })}

      {/* Overhead twin core + event cables + live packets */}
      {(lineState?.machines?.length ?? 0) > 0 && (
        <TwinCoreHub
          machineIds={(lineState?.machines ?? []).map((m) => m.machine_id)}
          packets={replay.active ? [] : packets}
          reducedMotion={reducedMotion}
        />
      )}

      <OrbitControls
        ref={controlsRef}
        makeDefault
        enableDamping
        dampingFactor={0.08}
        minDistance={4.5}
        maxDistance={26}
        maxPolarAngle={Math.PI / 2 - 0.12}
        minPolarAngle={0.22}
        target={[0, 1.2, -0.3]}
        onStart={() => {
          desiredPos.current = null;
          desiredTarget.current = null;
        }}
      />
    </>
  );
}
