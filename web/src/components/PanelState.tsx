import { AlertTriangle, CircleHelp, Loader2, WifiOff } from "lucide-react";
import styles from "./PanelState.module.css";

interface PanelStateProps {
  kind: "loading" | "empty" | "offline" | "error" | "unknown";
  title: string;
  detail?: string;
  action?: React.ReactNode;
}

export function PanelState({ kind, title, detail, action }: PanelStateProps) {
  const Icon =
    kind === "loading"
      ? Loader2
      : kind === "offline"
        ? WifiOff
        : kind === "error"
          ? AlertTriangle
          : CircleHelp;

  return (
    <div
      className={`${styles.box} ${kind === "unknown" ? "hatch-unknown" : ""} ${kind === "error" ? styles.error : ""}`}
      role={kind === "error" ? "alert" : "status"}
    >
      <Icon
        size={18}
        strokeWidth={2}
        className={kind === "loading" ? styles.spin : undefined}
        aria-hidden="true"
      />
      <div className={styles.copy}>
        <strong className={styles.title}>{title}</strong>
        {detail && <p className={styles.detail}>{detail}</p>}
      </div>
      {action && <div className={styles.action}>{action}</div>}
    </div>
  );
}
