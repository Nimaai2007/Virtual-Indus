import * as THREE from "three";

export { CAMERA_PRESETS, type CameraPreset, PALETTE } from "./cameraPresets";

export const MACHINE_ORDER = ["M1", "M2", "M3", "M4", "M5"] as const;
export const MACHINE_SPACING = 4.0;

export const MACHINE_POSITIONS: Record<string, [number, number, number]> = {
  M1: [-8, 0, 0],
  M2: [-4, 0, 0],
  M3: [0, 0, 0],
  M4: [4, 0, 0],
  M5: [8, 0, 0],
};

export const TWIN_CORE_POS: [number, number, number] = [0, 4.9, -1.8];

export function getMachineX(machineId: string, fallbackIndex = 0): number {
  const known = MACHINE_POSITIONS[machineId];
  if (known) return known[0];
  return (fallbackIndex - 2) * MACHINE_SPACING;
}

export function buildCableCurve(machineX: number): THREE.CatmullRomCurve3 {
  const start = new THREE.Vector3(machineX + 0.65, 1.32, 1.12);
  const lift = new THREE.Vector3(machineX + 0.5, 2.75, 0.35);
  const mid = new THREE.Vector3(machineX * 0.45, 4.35, -1.15);
  const end = new THREE.Vector3(TWIN_CORE_POS[0], TWIN_CORE_POS[1] - 0.35, TWIN_CORE_POS[2]);
  return new THREE.CatmullRomCurve3([start, lift, mid, end]);
}
