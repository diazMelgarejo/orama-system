import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { previewSwarm, launchSwarm } from "@/api/swarm";
import type {
  SwarmPreview,
  SwarmLaunchResult,
  TaskType,
  OptimizeFor,
  PreferredDevice,
} from "@/api/swarm";
import { StatusBadge } from "@/components/StatusBadge";

interface SwarmComposerProps {
  onPreview?: (preview: SwarmPreview) => void;
  onLaunch?: (result: SwarmLaunchResult) => void;
  previewData?: SwarmPreview;
  /** When set, preview and launch are off and this reason is shown beside them. */
  effectsOffReason?: string;
  /** Changes whenever live data is lost; a preview requested under an earlier value is dropped. */
  getLiveGeneration?: () => number;
}

const TASK_TYPES: { value: TaskType; label: string }[] = [
  { value: "reasoning", label: "Analysis" },
  { value: "coding", label: "Coding" },
  { value: "research", label: "Research" },
  { value: "ops", label: "Ops" },
];

const OPTIMIZE_OPTIONS: { value: OptimizeFor; label: string }[] = [
  { value: "quality", label: "Quality" },
  { value: "speed", label: "Speed" },
  { value: "reliability", label: "Reliability" },
];

const DEVICE_OPTIONS: { value: PreferredDevice; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "mac", label: "Mac (Ollama)" },
  { value: "windows", label: "Win (LM Studio)" },
  { value: "shared", label: "Shared / Cloud" },
];

const MAX_OBJECTIVE = 2000;

interface SegmentedControlProps<T extends string> {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}

function SegmentedControl<T extends string>({
  label,
  options,
  value,
  onChange,
}: SegmentedControlProps<T>) {
  return (
    <div>
      <span className="mb-1 block text-2xs uppercase tracking-wider text-ink-subtle">{label}</span>
      <div className="flex rounded border border-line bg-canvas-inset p-0.5">
        {options.map((opt) => (
          <button
            key={opt.value}
            type="button"
            onClick={() => onChange(opt.value)}
            className={`flex-1 rounded px-2 py-1 text-xs transition-colors ${
              value === opt.value
                ? "bg-canvas-raised text-ink font-medium shadow-sm"
                : "text-ink-muted hover:text-ink"
            }`}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function SwarmComposer({
  onPreview,
  onLaunch,
  previewData,
  effectsOffReason,
  getLiveGeneration,
}: SwarmComposerProps) {
  const [objective, setObjective] = useState(
    "Analyze the attached financial report and produce key risk factors, opportunities, and a 1-page executive summary.",
  );
  const [taskType, setTaskType] = useState<TaskType>("reasoning");
  const [optimize, setOptimize] = useState<OptimizeFor>("quality");
  const [device, setDevice] = useState<PreferredDevice>("auto");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [launchedPreviewId, setLaunchedPreviewId] = useState<string | null>(null);

  const previewMutation = useMutation({
    mutationFn: () =>
      previewSwarm({
        objective,
        task_type: taskType,
        optimize_for: optimize,
        preferred_device: device,
      }),
    onMutate: () => ({ generation: getLiveGeneration?.() }),
    onSuccess: (data, _variables, requested) => {
      if (requested?.generation !== getLiveGeneration?.()) return;
      setLaunchedPreviewId(null);
      onPreview?.(data);
    },
  });

  const launchMutation = useMutation({
    mutationFn: () =>
      launchSwarm({
        objective,
        task_type: taskType,
        optimize_for: optimize,
        preferred_device: device,
        approved: true,
        preview_id: previewData?.preview_id ?? "",
        approval_token: previewData?.approval_token ?? "",
      }),
    onSuccess: (data) => {
      if (previewData?.preview_id) {
        setLaunchedPreviewId(previewData.preview_id);
      }
      onLaunch?.(data);
    },
  });

  const charCount = objective.length;
  const hasApproval = Boolean(
    previewData?.preview_id?.trim() && previewData?.approval_token?.trim(),
  );
  const hardwareOk = previewData?.hardware_policy?.ok === true;
  const previewMatches =
    previewData?.objective === objective.trim() &&
    previewData?.task_type === taskType &&
    previewData?.optimize_for === optimize &&
    previewData?.preferred_device === device;
  const effectsOff = effectsOffReason !== undefined;
  const canPreview = !effectsOff && objective.trim().length >= 6;
  const approvalUnused =
    Boolean(previewData?.preview_id) && previewData?.preview_id !== launchedPreviewId;
  const canLaunch = canPreview && hasApproval && hardwareOk && previewMatches && approvalUnused;
  const needsPreview = canPreview && (!hasApproval || !previewMatches);
  const launchBlocked =
    launchMutation.isSuccess &&
    (launchMutation.data.accepted === false || launchMutation.data.launch_blocked === true);
  const orphanedJobs = launchMutation.data?.orphaned_jobs ?? [];
  const actionError = previewMutation.isError
    ? "preview failed"
    : launchMutation.isError
      ? "launch failed"
      : launchBlocked
        ? orphanedJobs.length
          ? `Launch blocked. Orphaned jobs: ${orphanedJobs.join(", ")}`
          : "Launch blocked."
      : hasApproval && !hardwareOk
        ? "Hardware policy blocked this preview."
        : null;

  return (
    <section className="mb-4 rounded border border-line bg-canvas-surface">
      <header className="flex items-center justify-between border-b border-line px-3 py-2">
        <h2 className="text-2xs font-mono uppercase tracking-wider text-ink-subtle">
          Swarm Composer
        </h2>
        <div className="flex items-center gap-2">
          {previewMutation.isPending && <StatusBadge tone="info" dot>previewing…</StatusBadge>}
          {launchMutation.isPending && <StatusBadge tone="info" dot>launching…</StatusBadge>}
          {launchMutation.isSuccess && launchBlocked && (
            <StatusBadge tone="err" dot={false}>launch blocked</StatusBadge>
          )}
          {launchMutation.isSuccess && !launchBlocked && (
            <StatusBadge tone="ok" dot={false}>session {launchMutation.data.session_id}</StatusBadge>
          )}
        </div>
      </header>

      <div className="space-y-3 p-3">
        {/* Objective textarea */}
        <div>
          <div className="mb-1 flex items-baseline justify-between">
            <span className="text-2xs uppercase tracking-wider text-ink-subtle">Objective</span>
            <span className={`text-2xs font-mono ${charCount > MAX_OBJECTIVE * 0.9 ? "text-status-warn" : "text-ink-subtle"}`}>
              {charCount}/{MAX_OBJECTIVE}
            </span>
          </div>
          <textarea
            value={objective}
            onChange={(e) => setObjective(e.target.value.slice(0, MAX_OBJECTIVE))}
            rows={3}
            placeholder="Describe what the swarm should accomplish…"
            className="w-full resize-none rounded border border-line bg-canvas-inset px-2.5 py-2 text-sm font-mono text-ink placeholder:text-ink-subtle focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
          />
        </div>

        {/* Task Type + Optimize For segmented controls */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SegmentedControl
            label="Task type"
            options={TASK_TYPES}
            value={taskType}
            onChange={setTaskType}
          />
          <SegmentedControl
            label="Optimize for"
            options={OPTIMIZE_OPTIONS}
            value={optimize}
            onChange={setOptimize}
          />
        </div>

        <div>
          <span className="mb-1 block text-2xs uppercase tracking-wider text-ink-subtle">Preferred Device</span>
          <select
            value={device}
            onChange={(e) => setDevice(e.target.value as PreferredDevice)}
            className="w-full rounded border border-line bg-canvas-inset px-2 py-1.5 text-xs font-mono text-ink focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
          >
            {DEVICE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </div>

        {/* Advanced Options */}
        <div>
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="flex items-center gap-1 text-2xs text-ink-subtle transition hover:text-ink"
          >
            <span className={`transition-transform duration-150 ${showAdvanced ? "rotate-90" : ""}`}>▶</span>
            Advanced Options
          </button>
          {showAdvanced && (
            <div className="mt-2 rounded border border-line bg-canvas-inset p-2.5 text-2xs text-ink-muted">
              <p className="font-mono">
                context profile, timeout_sec, max_workers, verifier_rubric, depth, session_id override — coming Phase 5
              </p>
            </div>
          )}
        </div>

        {/* Action buttons */}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            disabled={!canPreview || previewMutation.isPending}
            aria-describedby={effectsOff ? "effects-off-reason" : undefined}
            onClick={() => previewMutation.mutate()}
            className="rounded border border-line bg-canvas-raised px-3 py-1.5 text-xs text-ink transition hover:border-accent hover:text-accent disabled:opacity-40"
          >
            Preview Plan
          </button>
          <button
            type="button"
            disabled={!canLaunch || launchMutation.isPending}
            aria-describedby={effectsOff ? "effects-off-reason" : undefined}
            onClick={() => launchMutation.mutate()}
            className="rounded border border-accent bg-accent/10 px-4 py-1.5 text-xs font-semibold text-accent transition hover:bg-accent/20 disabled:opacity-40"
          >
            Launch Swarm
          </button>
          {/* Always mounted so a screen reader announces the reason when it appears. */}
          <p id="effects-off-reason" role="status" className="ml-auto text-xs text-ink-muted">
            {effectsOffReason ?? ""}
          </p>
          {!effectsOff && needsPreview && !actionError && (
            <p className="ml-auto text-2xs text-ink-muted">
              {hasApproval
                ? "Run Preview again — inputs changed since the last approval."
                : "Run Preview first to generate an approval token."}
            </p>
          )}
          {actionError && (
            <span className="ml-auto text-2xs text-status-err">
              {actionError}
            </span>
          )}
        </div>
      </div>
    </section>
  );
}
