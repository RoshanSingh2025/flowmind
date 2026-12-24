"use client";

import { useState, useMemo, useCallback } from "react";
import { ChevronLeft, ChevronRight, Search, AlertTriangle, CheckCircle, Info, Image as ImageIcon, Mic, Eye, AlertCircle } from "lucide-react";
import { cn } from "@/lib/utils";
import { AuthenticatedThumbnail } from "@/components/ui/authenticated-thumbnail";
import type { WorkflowStep, TranscriptSegment, Frame, EvidenceWarning } from "@/types/workflow";
import { EvidenceTimeline } from "./EvidenceTimeline";

export interface EvidenceViewerProps {
  workflowSteps: WorkflowStep[];
  transcriptSegments: TranscriptSegment[];
  frames: Frame[];
  currentTime?: number;
  onTimeChange?: (time: number) => void;
  duration?: number;
  videoUrl?: string;
}

const EVIDENCE_TYPE_ICONS = {
  audio: Mic,
  visual: Eye,
  both: CheckCircle,
  inferred: Info,
  uncertain: AlertTriangle,
  conflicting: AlertCircle,
};

const EVIDENCE_BG_CLASSES: Record<string, string> = {
  both: "bg-teal-500/15 border border-teal-500/30",
  audio: "bg-blue-500/15 border border-blue-500/30",
  visual: "bg-emerald-500/15 border border-emerald-500/30",
  inferred: "bg-amber-500/15 border border-amber-500/30",
  uncertain: "bg-orange-500/15 border border-orange-500/30",
};

const EVIDENCE_TEXT_CLASSES: Record<string, string> = {
  both: "text-teal-300",
  audio: "text-blue-300",
  visual: "text-emerald-300",
  inferred: "text-amber-300",
  uncertain: "text-orange-300",
};

const CONFIDENCE_BADGE_CLASSES: Record<string, string> = {
  very_high: "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
  high: "bg-blue-500/15 text-blue-300 border border-blue-500/30",
  moderate: "bg-amber-500/15 text-amber-300 border border-amber-500/30",
  low: "bg-orange-500/15 text-orange-300 border border-orange-500/30",
  very_low: "bg-red-500/15 text-red-300 border border-red-500/30",
  "0.9": "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30",
  "0.7": "bg-blue-500/15 text-blue-300 border border-blue-500/30",
  "0.5": "bg-amber-500/15 text-amber-300 border border-amber-500/30",
  "0.3": "bg-orange-500/15 text-orange-300 border border-orange-500/30",
  "0.1": "bg-red-500/15 text-red-300 border border-red-500/30",
};

export function EvidenceViewer({
  workflowSteps,
  transcriptSegments,
  frames,
  currentTime = 0,
  onTimeChange,
  duration = 0,
  videoUrl,
}: EvidenceViewerProps) {
  const [selectedStep, setSelectedStep] = useState<WorkflowStep | null>(null);
  const [activeTab, setActiveTab] = useState<"transcript" | "frames" | "warnings">("transcript");
  const [stepFilter, setStepFilter] = useState("");
  const [transcriptFilter, setTranscriptFilter] = useState("");
  const [showOnlyUnreviewed, setShowOnlyUnreviewed] = useState(false);

  // Sort steps by step number
  const sortedSteps = useMemo(
    () => [...workflowSteps].sort((a, b) => a.step_number - b.step_number),
    [workflowSteps]
  );

  const visibleSteps = useMemo(() => {
    const query = stepFilter.trim().toLowerCase();
    return sortedSteps.filter((step) => {
      if (showOnlyUnreviewed && step.review_status !== "pending") return false;
      if (!query) return true;
      return (
        step.action_title.toLowerCase().includes(query) ||
        (step.detailed_instructions ?? "").toLowerCase().includes(query) ||
        (step.interface_location ?? "").toLowerCase().includes(query)
      );
    });
  }, [sortedSteps, stepFilter, showOnlyUnreviewed]);

  // Filter transcript segments
  const filteredTranscript = useMemo(
    () =>
      transcriptSegments
        .filter((seg) =>
          seg.text.toLowerCase().includes(transcriptFilter.toLowerCase())
        )
        .sort((a, b) => a.start - b.start),
    [transcriptSegments, transcriptFilter]
  );

  // Generate warnings from steps (kept in sync with step card "Has warnings" badges)
  const warnings = useMemo((): EvidenceWarning[] => {
    const ws: EvidenceWarning[] = [];
    sortedSteps.forEach((step) => {
      if (step.evidence_completeness === "partial_audio") {
        ws.push({
          step_id: step.step_id,
          type: "missing_visual",
          message: `Step ${step.step_number}: Has audio evidence but no visual confirmation`,
          severity: "warning",
        });
      }
      if (step.evidence_completeness === "partial_visual") {
        ws.push({
          step_id: step.step_id,
          type: "missing_audio",
          message: `Step ${step.step_number}: Has visual evidence but no spoken instruction`,
          severity: "warning",
        });
      }
      if (step.contradictory_evidence && step.contradictory_evidence.length > 0) {
        step.contradictory_evidence.forEach((item) => {
          ws.push({
            step_id: step.step_id,
            type: "contradictory",
            message: `Step ${step.step_number}: ${item}`,
            severity: "error",
          });
        });
      } else if (step.evidence_completeness === "conflicting") {
        ws.push({
          step_id: step.step_id,
          type: "contradictory",
          message: `Step ${step.step_number}: Audio and visual evidence contradict each other`,
          severity: "error",
        });
      }
      if (step.uncertainty_explanation) {
        ws.push({
          step_id: step.step_id,
          type: "uncertainty",
          message: `Step ${step.step_number}: ${step.uncertainty_explanation}`,
          severity: "warning",
        });
      }
      if (step.missing_evidence && step.missing_evidence.length > 0) {
        step.missing_evidence.forEach((item) => {
          ws.push({
            step_id: step.step_id,
            type: "missing_evidence",
            message: `Step ${step.step_number}: Missing evidence — ${item}`,
            severity: "warning",
          });
        });
      }
      if (step.action_type === "inferred" || step.action_type === "uncertain") {
        ws.push({
          step_id: step.step_id,
          type: "inferred",
          message: `Step ${step.step_number}: Action is inferred, not directly observed`,
          severity: "info",
        });
      }
      if (step.confidence_assessment < 0.5) {
        ws.push({
          step_id: step.step_id,
          type: "low_confidence",
          message: `Step ${step.step_number}: Low confidence (${Math.round(step.confidence_assessment * 100)}%)`,
          severity: "warning",
        });
      }
    });
    return ws;
  }, [sortedSteps]);

  const warningStepIds = useMemo(
    () => new Set(warnings.map((w) => w.step_id)),
    [warnings]
  );

  const handleStepSelect = useCallback((step: WorkflowStep) => {
    setSelectedStep(step);
  }, []);

  const handleTimestampClick = useCallback((timestamp: number) => {
    if (onTimeChange) {
      onTimeChange(timestamp);
    }
  }, [onTimeChange]);

  const handlePrevStep = useCallback(() => {
    if (!selectedStep) return;
    const idx = sortedSteps.findIndex((s) => s.step_id === selectedStep.step_id);
    const prev = idx > 0 ? sortedSteps[idx - 1] : undefined;
    if (prev) {
      setSelectedStep(prev);
    }
  }, [selectedStep, sortedSteps]);

  const handleNextStep = useCallback(() => {
    if (!selectedStep) {
      const first = sortedSteps[0];
      if (first) setSelectedStep(first);
      return;
    }
    const idx = sortedSteps.findIndex((s) => s.step_id === selectedStep.step_id);
    const next = idx >= 0 && idx < sortedSteps.length - 1 ? sortedSteps[idx + 1] : undefined;
    if (next) {
      setSelectedStep(next);
    }
  }, [selectedStep, sortedSteps]);

  const formatTime = (seconds: number): string => {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, "0")}`;
  };

  const getReviewStatusColor = (status: string) => {
    switch (status) {
      case "approved": return "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
      case "rejected": return "bg-red-500/15 text-red-300 border border-red-500/30";
      case "reviewing": return "bg-blue-500/15 text-blue-300 border border-blue-500/30";
      case "edited": return "bg-indigo-500/15 text-indigo-300 border border-indigo-500/30";
      default: return "bg-white/10 text-muted border border-white/15";
    }
  };

  return (
    <div className="h-full flex flex-col">
      {/* Header with Video Player Placeholder */}
      {videoUrl && (
        <div className="relative aspect-video bg-black rounded-lg overflow-hidden mb-4">
          <video
            src={videoUrl}
            className="w-full h-full object-contain"
            controls
            onTimeUpdate={(e) => onTimeChange?.(e.currentTarget.currentTime)}
          />
          {currentTime > 0 && (
            <div className="absolute bottom-4 left-4 right-4 bg-black/70 text-white px-3 py-1 rounded text-sm font-mono">
              {formatTime(currentTime)} / {formatTime(duration)}
            </div>
          )}
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col lg:flex-row overflow-y-auto lg:overflow-hidden">
        {/* Left Panel: Steps List */}
        <div className="w-full lg:w-64 xl:w-72 flex-shrink-0 border-b lg:border-b-0 lg:border-r border-border/20 bg-background/50 flex flex-col max-h-72 lg:max-h-none">
          <div className="p-4 border-b border-border/20">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold">Workflow Steps</h3>
              <span className="text-xs text-muted">{sortedSteps.length} steps</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                aria-label="Filter workflow steps"
                placeholder="Filter steps..."
                value={stepFilter}
                onChange={(e) => setStepFilter(e.target.value)}
                className="min-w-0 flex-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-sm text-foreground placeholder:text-muted/60 focus:border-indigo-400/60 focus:outline-none"
              />
              <label className="flex shrink-0 items-center gap-1.5 text-xs text-muted whitespace-nowrap">
                <input
                  type="checkbox"
                  checked={showOnlyUnreviewed}
                  onChange={(e) => setShowOnlyUnreviewed(e.target.checked)}
                  className="rounded border-white/20 bg-white/5"
                />
                Pending only
              </label>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-2 space-y-2">
            {visibleSteps.length === 0 ? (
              <p className="py-8 text-center text-xs text-muted">No matching workflow steps.</p>
            ) : (
              visibleSteps.map((step) => {
                const Icon = EVIDENCE_TYPE_ICONS[step.evidence_type] || AlertTriangle;
                const isSelected = selectedStep?.step_id === step.step_id;
                const hasWarnings = warningStepIds.has(step.step_id);

                return (
                  <button
                    key={step.step_id}
                    type="button"
                    onClick={() => handleStepSelect(step)}
                    className={cn(
                      "w-full text-left p-3 rounded-lg border transition-all",
                      isSelected
                        ? "border-indigo-400/60 bg-indigo-500/15 shadow-sm"
                        : "border-white/10 bg-white/[0.02] hover:border-white/20 hover:bg-white/[0.05]"
                    )}
                  >
                    <div className="flex items-start gap-2">
                      <div className={cn(
                        "p-1.5 rounded flex-shrink-0",
                        EVIDENCE_BG_CLASSES[step.evidence_type] || "bg-orange-500/15 border border-orange-500/30"
                      )}>
                        <Icon className={cn(
                          "h-4 w-4",
                          EVIDENCE_TEXT_CLASSES[step.evidence_type] || "text-orange-300"
                        )} />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs text-indigo-300">Step {step.step_number}</span>
                          <span className={cn("px-1.5 py-0.5 rounded text-[10px] font-mono", getReviewStatusColor(step.review_status))}>
                            {step.review_status}
                          </span>
                        </div>
                        <p className={cn("text-sm font-medium truncate", isSelected ? "text-foreground" : "text-foreground/85")}>
                          {step.action_title}
                        </p>
                        <div className="flex items-center gap-2 mt-1 text-[11px] text-muted">
                          <span className="font-mono">{formatTime(step.start_timestamp)}</span>
                          <span className="text-muted/50">→</span>
                          <span className="font-mono">{step.end_timestamp !== null ? formatTime(step.end_timestamp) : "?"}</span>
                          <span className={cn("px-1.5 py-0.5 rounded font-mono text-[10px]", CONFIDENCE_BADGE_CLASSES[step.confidence_level] || "bg-amber-500/15 text-amber-300")}>
                            {Math.round(step.confidence_assessment * 100)}%
                          </span>
                        </div>
                        {hasWarnings && (
                          <div className="mt-1 flex items-center gap-1 text-[10px] text-amber-300">
                            <AlertTriangle className="h-3 w-3" />
                            <span>Has warnings</span>
                          </div>
                        )}
                      </div>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Center Panel: Evidence Timeline */}
        <div className="flex-1 min-w-0 border-b lg:border-b-0 lg:border-r border-border/20 p-3 xl:p-4 overflow-y-auto">
          <EvidenceTimeline
            workflowSteps={sortedSteps}
            transcriptSegments={transcriptSegments}
            frames={frames}
            currentTime={currentTime}
            onTimeChange={handleTimestampClick}
            onStepSelect={handleStepSelect}
            duration={duration}
          />
        </div>

        {/* Right Panel: Detail View */}
        <div className="w-full lg:w-[22rem] xl:w-[25rem] flex-shrink-0 flex flex-col min-h-[20rem] lg:min-h-0">
          {/* Tab Navigation */}
          <div className="border-b border-border/20">
            <nav className="grid grid-cols-3 -mb-px" aria-label="Evidence tabs">
              {[
                { id: "transcript", label: "Transcript", icon: Mic, count: filteredTranscript.length },
                { id: "frames", label: "Frames", icon: ImageIcon, count: frames.length },
                { id: "warnings", label: "Warnings", icon: AlertTriangle, count: warnings.length },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id as typeof activeTab)}
                  aria-current={activeTab === tab.id ? "true" : undefined}
                  className={cn(
                    "flex items-center justify-center gap-1 px-1 py-2.5 text-[11px] font-medium border-b-2 transition-colors whitespace-nowrap min-w-0 sm:gap-1.5 sm:px-2 sm:text-xs",
                    activeTab === tab.id
                      ? "border-indigo-400 text-indigo-300"
                      : "border-transparent text-muted hover:text-foreground"
                  )}
                >
                  <tab.icon className="hidden h-3.5 w-3.5 flex-shrink-0 sm:block" />
                  <span>{tab.label}</span>
                  {tab.count > 0 && (
                    <span className={cn(
                      "px-1.5 py-0.5 rounded-full text-[10px] font-mono flex-shrink-0",
                      activeTab === tab.id
                        ? "bg-indigo-500/20 text-indigo-300"
                        : "bg-white/10 text-muted"
                    )}>
                      {tab.count}
                    </span>
                  )}
                </button>
              ))}
            </nav>
          </div>

          {/* Tab Content */}
          <div className="flex-1 overflow-y-auto p-4">
            {activeTab === "transcript" && (
              <div className="space-y-3">
                <div className="relative">
                  <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-4 w-4 text-muted" />
                  <input
                    type="text"
                    placeholder="Search transcript..."
                    value={transcriptFilter}
                    onChange={(e) => setTranscriptFilter(e.target.value)}
                    className="w-full pl-8 pr-2 py-1.5 text-sm border border-border/30 rounded bg-background"
                  />
                </div>
                {filteredTranscript.length === 0 ? (
                  <p className="text-sm text-muted text-center py-8">No transcript segments found</p>
                ) : (
                  <div className="space-y-2 max-h-[400px] overflow-y-auto">
                    {filteredTranscript.map((seg, idx) => (
                      <button
                        key={idx}
                        onClick={() => handleTimestampClick(seg.start)}
                        className="w-full text-left p-3 rounded-lg border border-white/10 bg-white/[0.02] hover:border-indigo-400/40 hover:bg-white/[0.05] transition-colors"
                      >
                        <div className="flex items-center gap-2 text-xs text-muted mb-1">
                          <span className="font-mono">{formatTime(seg.start)}</span>
                          <span>→</span>
                          <span className="font-mono">{formatTime(seg.end)}</span>
                          <span className="ml-auto px-1.5 py-0.5 bg-blue-500/15 text-blue-300 border border-blue-500/30 rounded text-[10px] font-mono">
                            {Math.round(seg.confidence * 100)}%
                          </span>
                        </div>
                        <p className="text-sm">{seg.text}</p>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {activeTab === "frames" && (
              <div className="space-y-3">
                {frames.length === 0 ? (
                  <p className="text-sm text-muted text-center py-8">No screenshots available</p>
                ) : (
                  <div className="grid grid-cols-2 gap-2">
                    {frames.map((frame) => (
                      <button
                        key={frame.frame_index}
                        onClick={() => handleTimestampClick(frame.timestamp_seconds)}
                        className="relative aspect-video rounded-lg border border-border/20 overflow-hidden hover:border-indigo-400/50 transition-colors group"
                      >
                        <AuthenticatedThumbnail
                          src={frame.file_path}
                          alt={`Frame ${frame.frame_index}`}
                          className="w-full h-full object-cover"
                          fallback={
                            <div className="w-full h-full bg-muted flex items-center justify-center">
                              <ImageIcon className="h-8 w-8 text-muted/50" />
                            </div>
                          }
                        />
                        <div className="absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center p-2">
                          <div className="text-center text-white text-xs">
                            <p className="font-mono mb-1">{formatTime(frame.timestamp_seconds)}</p>
                            <p>Frame {frame.frame_index}</p>
                          </div>
                        </div>
                        <div className="absolute bottom-1 left-1 right-1 bg-black/70 text-white text-[10px] px-1.5 py-0.5 rounded font-mono">
                          {formatTime(frame.timestamp_seconds)}
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {activeTab === "warnings" && (
              <div className="space-y-3">
                {warnings.length === 0 ? (
                  <div className="text-center py-8">
                    <CheckCircle className="h-12 w-12 text-green-500 mx-auto mb-3" />
                    <p className="text-sm text-muted">No warnings - all steps have good evidence coverage</p>
                  </div>
                ) : (
                  <div className="space-y-2 max-h-[400px] overflow-y-auto">
                    {warnings.map((warning, idx) => {
                      const step = sortedSteps.find(s => s.step_id === warning.step_id);
                      const severityColors = {
                        error: "border-red-500/30 bg-red-500/10 text-red-200",
                        warning: "border-amber-500/30 bg-amber-500/10 text-amber-200",
                        info: "border-blue-500/30 bg-blue-500/10 text-blue-200",
                      };
                      const severityIconColors = {
                        error: "text-red-400",
                        warning: "text-amber-400",
                        info: "text-blue-400",
                      };
                      const severityIcons = {
                        error: AlertCircle,
                        warning: AlertTriangle,
                        info: Info,
                      };
                      const Icon = severityIcons[warning.severity];

                      return (
                        <div
                          key={idx}
                          className={cn(
                            "p-3 rounded-lg border",
                            severityColors[warning.severity]
                          )}
                        >
                          <div className="flex items-start gap-2">
                            <Icon className={cn("h-4 w-4 flex-shrink-0 mt-0.5", severityIconColors[warning.severity])} />
                            <div className="flex-1">
                              <p className="text-sm font-medium">{warning.message}</p>
                              {step && (
                                <p className="text-xs mt-1 opacity-85">
                                  Step {step.step_number}: {step.action_title}
                                </p>
                              )}
                            </div>
                            {step && (
                              <button
                                type="button"
                                onClick={() => {
                                  handleStepSelect(step);
                                  setActiveTab("transcript");
                                }}
                                className="text-xs px-2 py-1 rounded border border-white/15 bg-white/5 hover:bg-white/10 transition-colors"
                              >
                                Review
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Navigation Controls */}
          <div className="border-t border-border/20 p-3 flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={handlePrevStep}
              disabled={!selectedStep || sortedSteps.findIndex((s) => s.step_id === selectedStep.step_id) <= 0}
              className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-white/15 bg-white/5 rounded-lg hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Previous
            </button>
            <span className="font-mono text-[11px] text-muted">
              {selectedStep
                ? `Step ${sortedSteps.findIndex((s) => s.step_id === selectedStep.step_id) + 1} / ${sortedSteps.length}`
                : `${sortedSteps.length} step${sortedSteps.length === 1 ? "" : "s"}`}
            </span>
            <button
              type="button"
              onClick={handleNextStep}
              disabled={sortedSteps.length === 0 || (selectedStep !== null && sortedSteps.findIndex((s) => s.step_id === selectedStep.step_id) >= sortedSteps.length - 1)}
              className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-white/15 bg-white/5 rounded-lg hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}