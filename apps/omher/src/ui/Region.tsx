import { Component, useState, type CSSProperties, type ErrorInfo, type ReactNode } from "react";
import { t, type Key } from "../i18n";
import { readStored } from "../lib/storage";
import { crashDetails, type RegionName } from "./crash";

const STILL: Record<RegionName, Key> = { sidebar: "crash.still.sidebar", main: "crash.still.main", panel: "crash.still.panel" };
const PROBE = "omher.crashProbe";

// The stopped region's look, kept here (not in a stylesheet) so nothing changes on screen while nothing throws.
const S: Record<"box" | "title" | "still" | "acts" | "cause" | "details", CSSProperties> = {
  box: { display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 8, maxWidth: 520, margin: "48px auto", padding: "0 24px" },
  title: { margin: 0, fontSize: "var(--fs-md)", fontWeight: 600, color: "var(--ink)" },
  still: { margin: 0, fontSize: "var(--fs-sm)", color: "var(--body)" },
  acts: { display: "flex", flexWrap: "wrap", gap: 8, marginTop: 4 },
  cause: { margin: "4px 0 0", fontFamily: "var(--mono)", fontSize: "var(--fs-xs)", color: "var(--quiet)", overflowWrap: "anywhere" },
  details: {
    alignSelf: "stretch",
    margin: 0,
    padding: "8px 10px",
    maxHeight: 240,
    overflow: "auto",
    borderRadius: "var(--r-2)",
    background: "var(--raise)",
    fontFamily: "var(--mono)",
    fontSize: "var(--fs-2xs)",
    color: "var(--body)",
    whiteSpace: "pre-wrap",
    userSelect: "all",
  },
};

/** Dev builds only: throws while `omher.crashProbe` names its region, so an e2e spec can prove each boundary. */
function CrashProbe({ region }: { region: RegionName }) {
  if (import.meta.env?.DEV && readStored(PROBE) === region) throw new Error("crash probe");
  return null;
}

function Stopped({ region, error, stack, onRetry }: { region: RegionName; error: unknown; stack: string; onRetry: () => void }) {
  const [copy, setCopy] = useState<"idle" | "copied" | "refused">("idle");
  const { head, text } = crashDetails(region, error, stack);
  const copyDetails = () =>
    void navigator.clipboard.writeText(text).then(
      () => setCopy("copied"),
      () => setCopy("refused"),
    );
  return (
    <div style={S.box} role="alert" data-testid={`crash-${region}`}>
      <h2 style={S.title} data-testid="crash-title">
        {t("crash.title")}
      </h2>
      <p style={S.still} data-testid="crash-still">
        {t(STILL[region])}
      </p>
      <div style={S.acts}>
        <button type="button" className="pg-btn pri" onClick={onRetry}>
          {t("crash.retry")}
        </button>
        <button type="button" className="pg-btn" onClick={copyDetails}>
          {copy === "copied" ? t("crash.copied") : t("crash.copy")}
        </button>
      </div>
      <p style={S.cause}>
        {head}
      </p>
      {copy === "refused" && (
        <pre style={S.details}>
          {text}
        </pre>
      )}
    </div>
  );
}

interface Props {
  name: RegionName;
  /** A new value (another page, bot or session) clears a stopped region by itself. */
  resetKey?: string;
  children: ReactNode;
}
interface State {
  /** what was thrown, and where in the tree (filled a moment later by componentDidCatch); null while it draws */
  crash: { error: unknown; stack: string } | null;
  key: string | undefined;
}

/** One part of the app (the sidebar, the page, the panel): when something in it throws while it draws, it stops alone
 *  and says what happened, what still works and what to do. It adds no element of its own, so while nothing throws the
 *  page's DOM is exactly its children. */
export class Region extends Component<Props, State> {
  state: State = { crash: null, key: this.props.resetKey };

  static getDerivedStateFromError(error: unknown): Partial<State> {
    return { crash: { error, stack: "" } };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return props.resetKey === state.key ? null : { key: props.resetKey, crash: null };
  }

  componentDidCatch(_error: unknown, info: ErrorInfo) {
    this.setState((s) => (s.crash ? { crash: { ...s.crash, stack: info.componentStack ?? "" } } : null));
  }

  render() {
    const { name, children } = this.props;
    const { crash } = this.state;
    if (crash) return <Stopped region={name} error={crash.error} stack={crash.stack} onRetry={() => this.setState({ crash: null })} />;
    return (
      <>
        <CrashProbe region={name} />
        {children}
      </>
    );
  }
}
