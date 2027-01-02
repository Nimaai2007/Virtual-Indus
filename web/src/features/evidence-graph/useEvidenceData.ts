import { useEffect, useState } from "react";
import {
  fetchCompareExposure,
  fetchEvents,
  fetchIncidentDetail,
  fetchTraceUnits,
  fetchUnitVisits,
  type UnitTraceItem,
} from "../../lib/api";
import { MAX_EVENTS_API_LIMIT } from "../../lib/constants";
import type {
  ExposureComparison,
  IncidentRecord,
  LineEvent,
  UnitVisitRecord,
} from "../../types/contracts";

const NON_HEARTBEAT_TYPES: LineEvent["type"][] = [
  "state_change",
  "anomaly",
  "inspection",
  "data_quality",
  "cycle_complete",
];

/**
 * Fetches incident subgraph data using targeted non-heartbeat /events queries
 * anchored at `opened_ts - timeWindowMin`, avoiding the 500-event heartbeat flood.
 */
export function useEvidenceData(
  activeIncidentId: string | null,
  activeIncident: IncidentRecord | null,
  timeWindowMin: number
) {
  const [incidentDetail, setIncidentDetail] = useState<IncidentRecord | null>(null);
  const [queriedEvents, setQueriedEvents] = useState<LineEvent[]>([]);
  const [unitVisits, setUnitVisits] = useState<UnitVisitRecord[]>([]);
  const [unitTraces, setUnitTraces] = useState<UnitTraceItem[]>([]);
  const [exposureData, setExposureData] = useState<ExposureComparison[]>([]);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setFetchError(null);
      try {
        if (activeIncidentId && activeIncident) {
          const startTs = Math.max(0, activeIncident.opened_ts - timeWindowMin * 60_000);
          const endTs = activeIncident.updated_ts + 60_000;
          const [detailResp, visitsResp, tracesResp, exposureResp, ...eventChunks] =
            await Promise.all([
              fetchIncidentDetail(activeIncidentId).catch(() => null),
              fetchUnitVisits().catch(() => []),
              fetchTraceUnits({ limit: 80 }).catch(() => []),
              fetchCompareExposure({
                affectedMachineId: activeIncident.affected_machine_id,
              }).catch(() => []),
              ...NON_HEARTBEAT_TYPES.map((evType) =>
                fetchEvents({
                  limit: Math.floor(MAX_EVENTS_API_LIMIT / 2),
                  eventType: evType,
                  startTs,
                  endTs,
                }).catch(() => [] as LineEvent[])
              ),
            ]);
          if (!active) return;
          setIncidentDetail(detailResp?.incident ?? activeIncident);
          setUnitVisits(visitsResp);
          setUnitTraces(tracesResp);
          setExposureData(exposureResp);
          setQueriedEvents(eventChunks.flat());
        } else {
          const evChunks = await Promise.all(
            NON_HEARTBEAT_TYPES.slice(0, 4).map((evType) =>
              fetchEvents({ limit: 40, eventType: evType }).catch(() => [] as LineEvent[])
            )
          );
          if (!active) return;
          setIncidentDetail(null);
          setQueriedEvents(evChunks.flat());
          setExposureData([]);
        }
      } catch (err) {
        if (!active) return;
        setFetchError(err instanceof Error ? err.message : String(err));
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [
    activeIncidentId,
    activeIncident?.opened_ts,
    activeIncident?.updated_ts,
    activeIncident?.affected_machine_id,
    timeWindowMin,
  ]);

  return { incidentDetail, queriedEvents, unitVisits, unitTraces, exposureData, fetchError, loading };
}
