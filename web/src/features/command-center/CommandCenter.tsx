import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Shell } from "@/components/Shell";
import { fetchAppState } from "@/api/appState";
import type { SwarmPreview } from "@/api/swarm";
import type { Artifact } from "@/api/artifacts";
import { listJobArtifacts } from "@/api/artifacts";
import { mockArtifactList, mockJobs, mockState, mockSwarmPreview } from "@/data/mockState";
import { ReadinessStrip } from "./ReadinessStrip";
import { SwarmComposer } from "./SwarmComposer";
import { WorkerAssignments } from "./WorkerAssignments";
import { RunsTable } from "./RunsTable";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { RoutingView } from "@/features/routing/RoutingView";
import { KnowledgePortal } from "@/features/knowledge/KnowledgePortal";
import { KeyEntryForm } from "@/features/settings/KeyEntryForm";
import {
  resolveDisplayState,
  resolveJobs,
  resolveLatestJobId,
} from "./commandCenterState";
import { usePortalNotifications } from "./usePortalNotifications";
import { UNAVAILABLE_STATE, effectsOffReason, isDemoMode, provenanceOf } from "./dataProvenance";

type Page = "command" | "composer" | "runs" | "routing" | "artifacts" | "settings" | "docs";

/**
 * Command Center — operator console root.
 *
 * Layout (mockup-matched):
 *   ┌──────────────────────────────────────────────────┐
 *   │  ReadinessStrip (full width, 4 tiles)            │
 *   ├──────────────────────┬───────────────────────────┤
 *   │  SwarmComposer ~60%  │  WorkerAssignments ~40%   │
 *   ├──────────────────────┴───────────────────────────┤
 *   │  RunsTable (full width)                          │
 *   │  ArtifactsPanel (full width)                     │
 *   └──────────────────────────────────────────────────┘
 */
export function CommandCenter() {
  const [page, setPage] = useState<Page>("command");
  const demo = isDemoMode();
  const [preview, setPreview] = useState<SwarmPreview | undefined>(demo ? mockSwarmPreview : undefined);
  usePortalNotifications();

  const appStateQuery = useQuery({
    queryKey: ["appState"],
    queryFn: ({ signal }) => fetchAppState(signal),
    refetchInterval: 5_000,
    refetchIntervalInBackground: false,
  });

  // A resumed fetch reports no pause and no error while its answer is outstanding, so remember what was on
  // screen when it paused and stay stale until something newer arrives.
  const [pauseMark, setPauseMark] = useState<number | null>(null);
  const isPaused = appStateQuery.fetchStatus === "paused";
  if (isPaused && pauseMark !== appStateQuery.dataUpdatedAt) setPauseMark(appStateQuery.dataUpdatedAt);

  const provenance = provenanceOf(
    {
      hasData: appStateQuery.data !== undefined,
      isError: appStateQuery.isError,
      isPending: appStateQuery.isPending,
      isPaused,
      awaitingFreshAnswer: pauseMark === appStateQuery.dataUpdatedAt,
      dataUpdatedAt: appStateQuery.dataUpdatedAt,
    },
    demo,
  );
  const offReason = effectsOffReason(provenance);
  // Losing live data invalidates the approval, and any preview still on its way from before the loss.
  const previewUsable = provenance.kind === "live" || provenance.kind === "demo";
  const liveGenerationRef = useRef(0);
  useEffect(() => {
    if (previewUsable) return;
    liveGenerationRef.current += 1;
    setPreview(undefined);
  }, [previewUsable]);
  const getLiveGeneration = () => liveGenerationRef.current;
  const shownPreview = previewUsable ? preview : undefined;
  const state = resolveDisplayState(demo ? undefined : appStateQuery.data, demo ? mockState : UNAVAILABLE_STATE);
  const jobs = resolveJobs(state, demo ? mockJobs : []);
  const latestJobId = resolveLatestJobId(jobs);

  const artifactsQuery = useQuery({
    queryKey: ["jobArtifacts", latestJobId],
    queryFn: ({ signal }) => listJobArtifacts(String(latestJobId ?? ""), signal),
    enabled: Boolean(latestJobId) && !demo,
    refetchInterval: 10_000,
  });

  const artifacts: Artifact[] = artifactsQuery.data?.artifacts ?? (demo ? mockArtifactList : []);

  function renderPage() {
    switch (page) {
      case "routing":
        return <RoutingView state={state} />;

      case "runs":
        return <RunsTable jobs={jobs} />;

      case "artifacts":
        return <ArtifactsPanel artifacts={artifacts} />;

      case "docs":
        return <KnowledgePortal />;

      case "settings":
        return <KeyEntryForm />;

      case "composer":
        return (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
            <div className="lg:col-span-3">
              <SwarmComposer
                previewData={shownPreview}
                effectsOffReason={offReason}
                getLiveGeneration={getLiveGeneration}
                onPreview={(p) => setPreview(p)}
                onLaunch={() => { /* jobs poll picks up within 5s */ }}
              />
            </div>
            <div className="lg:col-span-2">
              <WorkerAssignments preview={shownPreview} />
            </div>
          </div>
        );

      case "command":
      default:
        return (
          <>
            {/* Readiness row */}
            <ReadinessStrip state={state} />

            {/* Main 2-column region: Composer + Workers */}
            <div className="mb-4 grid grid-cols-1 gap-4 lg:grid-cols-5">
              <div className="lg:col-span-3">
                <SwarmComposer
                  previewData={shownPreview}
                  effectsOffReason={offReason}
                  getLiveGeneration={getLiveGeneration}
                  onPreview={(p) => setPreview(p)}
                  onLaunch={() => { /* jobs poll picks up within 5s */ }}
                />
              </div>
              <div className="lg:col-span-2">
                <WorkerAssignments preview={shownPreview} />
              </div>
            </div>

            {/* Runs table */}
            <RunsTable jobs={jobs} />

            {/* Artifacts */}
            <ArtifactsPanel artifacts={artifacts} />
          </>
        );
    }
  }

  return (
    <Shell
      state={state}
      provenance={provenance}
      isFetching={appStateQuery.isFetching}
      activePage={page}
      onNavigate={(p) => setPage(p as Page)}
    >
      {renderPage()}

      {provenance.kind === "demo" && (
        <div role="status" className="mt-2 rounded border border-status-warn/40 bg-status-warn/5 px-3 py-2 text-xs text-status-warn">
          Demo data: these are fixtures, not your system. Preview and launch are off.
        </div>
      )}
      {(provenance.kind === "unavailable" || provenance.kind === "stale") && (
        <div role="alert" className="mt-2 rounded border border-status-err/40 bg-status-err/5 px-3 py-2 text-xs text-status-err">
          /api/app/state unreachable — live data unavailable; nothing shown here is current
          {provenance.kind === "stale" && provenance.lastGoodAt > 0 ? ` (last good answer ${new Date(provenance.lastGoodAt).toLocaleTimeString()})` : ""}
          . Check that portal_server.py is running on port 8002.
        </div>
      )}
    </Shell>
  );
}
