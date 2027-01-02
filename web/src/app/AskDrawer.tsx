import { MessageSquareCode, X } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { EvidenceChip } from "../components/EvidenceChip";
import { ApiError, postAsk } from "../lib/api";
import { ASK_RATE_LIMIT_PER_MIN } from "../lib/constants";
import { useTwinStore } from "../store/useTwinStore";
import type { AskResponse } from "../types/contracts";
import styles from "./AskDrawer.module.css";

export function AskDrawer() {
  const open = useTwinStore((s) => s.askDrawerOpen);
  const setOpen = useTwinStore((s) => s.setAskDrawerOpen);
  const selectedIncidentId = useTwinStore((s) => s.selectedIncidentId);
  const incidents = useTwinStore((s) => s.incidents);

  const [question, setQuestion] = useState("");
  const [incidentId, setIncidentId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AskResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rateLimitedSec, setRateLimitedSec] = useState<number | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        useTwinStore.getState().toggleAskDrawer();
      } else if (e.key === "Escape" && useTwinStore.getState().askDrawerOpen) {
        useTwinStore.getState().setAskDrawerOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (open) {
      setIncidentId(selectedIncidentId ?? "");
      window.setTimeout(() => inputRef.current?.focus(), 60);
    }
  }, [open, selectedIncidentId]);

  useEffect(() => {
    if (rateLimitedSec === null || rateLimitedSec <= 0) return;
    const t = window.setTimeout(() => {
      setRateLimitedSec((prev) => (prev !== null && prev > 1 ? prev - 1 : null));
    }, 1000);
    return () => window.clearTimeout(t);
  }, [rateLimitedSec]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;
    setLoading(true);
    setError(null);
    setRateLimitedSec(null);
    try {
      const resp = await postAsk({
        question: trimmed,
        incident_id: incidentId || null,
      });
      setResult(resp);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        const wait = err.retryAfterSec ?? 60;
        setRateLimitedSec(wait);
        setError(
          `Rate limit reached (${ASK_RATE_LIMIT_PER_MIN} requests per minute). Try again in ~${wait}s.`
        );
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.div
            className={styles.backdrop}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.14 }}
            onClick={() => setOpen(false)}
          />
          <motion.aside
            className={styles.drawer}
            role="dialog"
            aria-modal="true"
            aria-label="Ask the twin"
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
          >
            <div className={styles.header}>
              <div className={styles.titleRow}>
                <MessageSquareCode size={18} strokeWidth={2.2} aria-hidden="true" />
                <h2>Ask the twin</h2>
              </div>
              <button
                type="button"
                className="vi-btn"
                onClick={() => setOpen(false)}
                aria-label="Close Ask drawer"
              >
                <X size={14} strokeWidth={2.4} />
              </button>
            </div>

            <p className={styles.hint}>
              Queries the read-only reasoner grounded on twin core facts. Limit:{" "}
              {ASK_RATE_LIMIT_PER_MIN} requests per minute.
            </p>

            <form className={styles.form} onSubmit={(e) => void handleSubmit(e)}>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>Incident context (optional)</span>
                <select
                  className="vi-input"
                  value={incidentId}
                  onChange={(e) => setIncidentId(e.target.value)}
                >
                  <option value="">Line-wide context</option>
                  {incidents.map((inc) => (
                    <option key={inc.incident_id} value={inc.incident_id}>
                      {inc.incident_id} · {inc.title}
                    </option>
                  ))}
                </select>
              </label>

              <label className={styles.field}>
                <span className={styles.fieldLabel}>Question</span>
                <input
                  ref={inputRef}
                  type="text"
                  className="vi-input"
                  placeholder="Ask a question about line state, bottleneck, or incidents..."
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                />
              </label>

              <button
                type="submit"
                className="vi-btn vi-btn-indigo"
                disabled={loading || !question.trim() || rateLimitedSec !== null}
              >
                {loading
                  ? "Asking..."
                  : rateLimitedSec !== null
                    ? `Rate limited (${rateLimitedSec}s)`
                    : "Ask"}
              </button>
            </form>

            {error && (
              <div className={styles.errorBox} role="alert">
                {error}
              </div>
            )}

            {result && (
              <div className={styles.result}>
                <div className={styles.resultHeader}>
                  <span className={`${styles.statusBadge} ${styles[`status_${result.status}`]}`}>
                    Status: {result.status}
                  </span>
                  {result.answer && (
                    <span className={styles.confidenceBadge}>
                      Confidence: {result.answer.confidence}
                    </span>
                  )}
                  {result.latency_ms !== null && result.latency_ms !== undefined && (
                    <span className={`${styles.latency} mono`}>{result.latency_ms} ms</span>
                  )}
                </div>

                {result.answer ? (
                  <>
                    <div className={styles.headline}>{result.answer.headline}</div>
                    {result.answer.suspected_root_cause && (
                      <div className={styles.block}>
                        <strong>Association:</strong> {result.answer.suspected_root_cause}
                      </div>
                    )}
                    {result.answer.insufficient_evidence && (
                      <div className={styles.warnInline}>
                        Insufficient evidence flagged by reasoner.
                      </div>
                    )}
                    <div className={styles.block}>
                      <span className={styles.subTitle}>Evidence events</span>
                      {(result.answer.evidence?.length ?? 0) > 0 ? (
                        <div className={styles.chips}>
                          {result.answer.evidence?.map((eid) => (
                            <EvidenceChip key={eid} eventId={eid} compact />
                          ))}
                        </div>
                      ) : (
                        <span className={styles.muted}>—</span>
                      )}
                    </div>
                    {(result.answer.unknowns?.length ?? 0) > 0 && (
                      <div className={styles.block}>
                        <span className={styles.subTitle}>Unknowns</span>
                        <ul className={styles.list}>
                          {result.answer.unknowns?.map((u, idx) => (
                            <li key={idx}>{u}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </>
                ) : (
                  <div className={styles.fallbackBox}>
                    {result.template_summary ?? "No response."}
                  </div>
                )}

                {(result.rejected_reasons?.length ?? 0) > 0 && (
                  <div className={styles.block}>
                    <span className={styles.subTitle}>Guardrail notes</span>
                    <ul className={styles.list}>
                      {result.rejected_reasons?.map((r, idx) => (
                        <li key={idx}>{r}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
