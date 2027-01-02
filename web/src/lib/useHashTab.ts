export type AppTab =
  | "live-floor"
  | "evidence-graph"
  | "performance"
  | "incidents"
  | "what-if"
  | "unit-trace";

export const APP_TABS: readonly AppTab[] = [
  "live-floor",
  "evidence-graph",
  "performance",
  "incidents",
  "what-if",
  "unit-trace",
] as const;

export function parseTabFromHash(hash: string): AppTab {
  const cleaned = hash.replace(/^#\/?/, "").split("?")[0]?.trim();
  if ((APP_TABS as readonly string[]).includes(cleaned)) {
    return cleaned as AppTab;
  }
  return "live-floor";
}

export function writeTabToHash(tab: AppTab): void {
  const next = `#${tab}`;
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next);
  }
}
