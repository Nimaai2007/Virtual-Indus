export interface CameraPreset {
  id: string;
  label: string;
  position: [number, number, number];
  target: [number, number, number];
}

export const CAMERA_PRESETS: CameraPreset[] = [
  { id: "line", label: "Whole line", position: [0.5, 9.6, 15.2], target: [0, 1.2, -0.3] },
  { id: "M1", label: "M1", position: [-5.8, 3.8, 5.8], target: [-8, 1.2, 0] },
  { id: "M2", label: "M2", position: [-1.8, 3.8, 5.8], target: [-4, 1.2, 0] },
  { id: "M3", label: "M3", position: [2.2, 3.8, 5.8], target: [0, 1.2, 0] },
  { id: "M4", label: "M4", position: [6.2, 3.8, 5.8], target: [4, 1.2, 0] },
  { id: "M5", label: "M5", position: [10.2, 3.8, 5.8], target: [8, 1.2, 0] },
];

export const PALETTE = {
  cream: "#f4f1de",
  creamDesat: "#b8b5a7",
  indigo: "#3d405b",
  indigoDeep: "#2b2e43",
  indigoMid: "#6b6e90",
  indigoPale: "#dfe0ea",
  sage: "#81b29a",
  sageDeep: "#48705d",
  sand: "#f2cc8f",
  sandDeep: "#c99c52",
  terracotta: "#e07a5f",
  terracottaDark: "#9c3d26",
} as const;
