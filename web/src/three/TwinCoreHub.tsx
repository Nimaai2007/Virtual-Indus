import { Html } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import { EVENT_PACKET_COLORS } from "../lib/stateVisuals";
import type { PacketPulse } from "../store/useTwinStore";
import { buildCableCurve, getMachineX, PALETTE, TWIN_CORE_POS } from "./lineLayout";

interface TwinCoreHubProps {
  machineIds: string[];
  packets: PacketPulse[];
  reducedMotion: boolean;
}

const PACKET_DURATION_MS = 1200;

/**
 * Overhead twin core hub + cables from each bolted agent box + animated event packets.
 */
export function TwinCoreHub({ machineIds, packets, reducedMotion }: TwinCoreHubProps) {
  const coreMeshRef = useRef<THREE.Mesh | null>(null);
  const ringRef = useRef<THREE.Mesh | null>(null);
  const packetGroupRef = useRef<THREE.Group | null>(null);

  const cables = useMemo(() => {
    const map = new Map<string, { curve: THREE.CatmullRomCurve3; geometry: THREE.TubeGeometry }>();
    machineIds.forEach((mid, idx) => {
      const curve = buildCableCurve(getMachineX(mid, idx));
      const geometry = new THREE.TubeGeometry(curve, 24, 0.028, 6, false);
      map.set(mid, { curve, geometry });
    });
    return map;
  }, [machineIds]);

  useEffect(() => {
    return () => {
      for (const entry of cables.values()) {
        entry.geometry.dispose();
      }
    };
  }, [cables]);

  const tempPos = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (!reducedMotion) {
      if (coreMeshRef.current) {
        coreMeshRef.current.rotation.y = t * 0.25;
      }
      if (ringRef.current) {
        ringRef.current.rotation.z = -t * 0.18;
      }
    }

    const group = packetGroupRef.current;
    if (!group) return;
    const nowWall = Date.now();
    for (const child of group.children) {
      const mid = child.userData.machineId as string | undefined;
      const wallMs = child.userData.wallMs as number | undefined;
      if (!mid || !wallMs) continue;
      const entry = cables.get(mid);
      if (!entry) continue;
      const progress = reducedMotion
        ? 0.55
        : Math.min(1, Math.max(0, (nowWall - wallMs) / PACKET_DURATION_MS));
      if (progress >= 1 && !reducedMotion) {
        child.visible = false;
      } else {
        child.visible = true;
        entry.curve.getPoint(progress, tempPos);
        child.position.copy(tempPos);
      }
    }
  });

  return (
    <group>
      {/* Twin core hub */}
      <group position={TWIN_CORE_POS}>
        <mesh ref={coreMeshRef} castShadow>
          <octahedronGeometry args={[0.58, 0]} />
          <meshStandardMaterial color={PALETTE.cream} roughness={0.35} metalness={0.25} />
        </mesh>
        <mesh ref={ringRef} rotation={[Math.PI / 2, 0, 0]}>
          <torusGeometry args={[0.92, 0.045, 8, 32]} />
          <meshStandardMaterial color={PALETTE.sand} roughness={0.45} />
        </mesh>
        <Html position={[0, 1.0, 0]} center distanceFactor={18} zIndexRange={[10, 0]}>
          <div
            style={{
              padding: "2px 7px",
              border: "1.5px solid #f4f1de",
              background: "#2b2e43",
              color: "#f4f1de",
              fontFamily: "var(--font-display)",
              fontSize: 10,
              fontWeight: 700,
              whiteSpace: "nowrap",
              pointerEvents: "none",
            }}
          >
            Twin core
          </div>
        </Html>
      </group>

      {/* Cables connecting agent boxes to hub */}
      {Array.from(cables.entries()).map(([mid, entry]) => (
        <mesh key={mid} geometry={entry.geometry}>
          <meshStandardMaterial color={PALETTE.indigoPale} roughness={0.7} transparent opacity={0.55} />
        </mesh>
      ))}

      {/* Real WebSocket event packets */}
      <group ref={packetGroupRef}>
        {packets.map((pkt) => (
          <mesh
            key={pkt.id}
            userData={{ machineId: pkt.machineId, wallMs: pkt.wallMs }}
          >
            <boxGeometry args={pkt.eventType === "heartbeat" ? [0.12, 0.12, 0.12] : [0.18, 0.18, 0.18]} />
            <meshBasicMaterial
              color={EVENT_PACKET_COLORS[pkt.eventType] ?? PALETTE.cream}
            />
          </mesh>
        ))}
      </group>
    </group>
  );
}
