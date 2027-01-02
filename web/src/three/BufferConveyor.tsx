import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { BufferSnapshot } from "../types/contracts";
import { PALETTE } from "./lineLayout";

interface BufferConveyorProps {
  buffer: BufferSnapshot;
  xPosition: number;
}

/**
 * Serial conveyor buffer between two adjacent machines.
 * Renders exact `level` of `capacity` parts using a single InstancedMesh.
 */
export function BufferConveyor({ buffer, xPosition }: BufferConveyorProps) {
  const cap = Math.max(1, buffer.capacity);
  const filled = Math.max(0, Math.min(cap, buffer.level));
  const isFull = filled >= cap;

  const partMeshRef = useRef<THREE.InstancedMesh | null>(null);
  const slotMeshRef = useRef<THREE.InstancedMesh | null>(null);
  const dummy = useMemo(() => new THREE.Object3D(), []);

  const span = 2.15;
  const cols = Math.min(cap, 6);
  const rows = Math.ceil(cap / cols);
  const stepX = span / Math.max(cols, 1);

  useEffect(() => {
    if (slotMeshRef.current) {
      for (let i = 0; i < cap; i++) {
        const col = i % cols;
        const row = Math.floor(i / cols);
        const px = -span / 2 + stepX * (col + 0.5);
        const pz = rows > 1 ? (row - (rows - 1) / 2) * 0.42 : 0;
        dummy.position.set(px, 0.72, pz);
        dummy.scale.set(1, 1, 1);
        dummy.updateMatrix();
        slotMeshRef.current.setMatrixAt(i, dummy.matrix);
      }
      slotMeshRef.current.instanceMatrix.needsUpdate = true;
    }

    if (partMeshRef.current) {
      for (let i = 0; i < cap; i++) {
        if (i < filled) {
          const col = i % cols;
          const row = Math.floor(i / cols);
          const px = -span / 2 + stepX * (col + 0.5);
          const pz = rows > 1 ? (row - (rows - 1) / 2) * 0.42 : 0;
          dummy.position.set(px, 0.87, pz);
          dummy.scale.set(1, 1, 1);
        } else {
          dummy.position.set(0, -10, 0);
          dummy.scale.set(0.0001, 0.0001, 0.0001);
        }
        dummy.updateMatrix();
        partMeshRef.current.setMatrixAt(i, dummy.matrix);
      }
      partMeshRef.current.instanceMatrix.needsUpdate = true;
    }
  }, [cap, cols, dummy, filled, rows, stepX]);

  return (
    <group position={[xPosition, 0, 0]}>
      {/* Conveyor frame bed */}
      <mesh position={[0, 0.62, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.4, 0.14, 1.02]} />
        <meshStandardMaterial color={PALETTE.indigo} roughness={0.65} metalness={0.25} />
      </mesh>
      {/* Side rails */}
      <mesh position={[0, 0.78, 0.48]} castShadow>
        <boxGeometry args={[2.4, 0.16, 0.08]} />
        <meshStandardMaterial
          color={isFull ? PALETTE.terracotta : PALETTE.indigoPale}
          roughness={0.5}
        />
      </mesh>
      <mesh position={[0, 0.78, -0.48]} castShadow>
        <boxGeometry args={[2.4, 0.16, 0.08]} />
        <meshStandardMaterial
          color={isFull ? PALETTE.terracotta : PALETTE.indigoPale}
          roughness={0.5}
        />
      </mesh>
      {/* Support legs */}
      {[-0.9, 0.9].map((lx) =>
        [-0.36, 0.36].map((lz) => (
          <mesh key={`${lx}-${lz}`} position={[lx, 0.28, lz]} castShadow>
            <boxGeometry args={[0.1, 0.56, 0.1]} />
            <meshStandardMaterial color={PALETTE.indigoDeep} roughness={0.7} />
          </mesh>
        ))
      )}

      {/* Full buffer stop bar */}
      {isFull && (
        <mesh position={[1.08, 0.96, 0]} castShadow>
          <boxGeometry args={[0.08, 0.28, 0.96]} />
          <meshStandardMaterial color={PALETTE.terracottaDark} roughness={0.45} />
        </mesh>
      )}

      {/* Empty slot sockets */}
      <instancedMesh ref={slotMeshRef} args={[undefined, undefined, cap]}>
        <boxGeometry args={[0.26, 0.04, 0.34]} />
        <meshStandardMaterial color={PALETTE.indigoMid} roughness={0.85} />
      </instancedMesh>

      {/* Filled parts (exact level count) */}
      <instancedMesh ref={partMeshRef} args={[undefined, undefined, cap]} castShadow receiveShadow>
        <boxGeometry args={[0.24, 0.24, 0.32]} />
        <meshStandardMaterial
          color={isFull ? PALETTE.terracotta : PALETTE.cream}
          roughness={0.45}
        />
      </instancedMesh>
    </group>
  );
}
