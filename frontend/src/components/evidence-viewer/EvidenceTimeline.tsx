"use client";

import { useState, useMemo, useCallback, useEffect } from "react";
import { ChevronLeft, ChevronRight, Play, Pause } from "lucide-react";
import { cn } from "@/lib/utils";
import type { WorkflowStep, TimelineEvent, EvidenceIndicator, TranscriptSegment, Frame } from "@/types/workflow";

export interface EvidenceTimelineProps {
  workflowSteps: WorkflowStep[];
  transcriptSegments: TranscriptSegment[];
  frames: Frame[];
  currentTime?: number;
  onTimeChange?: (time: number) => void;
  onStepSelect?: (step: WorkflowStep) => void;
  duration?: number;
}

const DEFAULT_EVIDENCE_INDICATOR: EvidenceIndicator = {
  type: "uncertain",
  label: "Uncertain",
  color: "bg-orange-500",
  tooltip: "Conflicting or insufficient evidence",
};

const CONFLICTING_EVIDENCE_INDICATOR: EvidenceIndicator = {
  type: "contradictory",
  label: "Conflicting",
  color: "bg-red-500",
  tooltip: "Audio and visual evidence disagree",
};

const EVIDENCE_INDICATORS: Record<string, EvidenceIndicator> = {
  audio: { type: "audio", label: "Audio", color: "bg-blue-500", tooltip: "Based on spoken instruction only" },
  visual: { type: "visual", label: "Visual", color: "bg-green-500", tooltip: "Based on visual observation only" },
  both: { type: "both", label: "Corroborated", color: "bg-teal-500", tooltip: "Supported by both audio and visual evidence" },
  inferred: { type: "inferred", label: "Inferred", color: "bg-amber-500", tooltip: "Reasonable inference from context" },
  uncertain: DEFAULT_EVIDENCE_INDICATOR,
  conflicting: CONFLICTING_EVIDENCE_INDICATOR,
};

function formatTime(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function EvidenceTimeline({
  workflowSteps,
  transcriptSegments,
  frames,
  currentTime = 0,
  onTimeChange,
  onStepSelect,
  duration = 0,
}: EvidenceTimelineProps) {
  const [isPlaying, setIsPlaying] = useState(false);
  const [selectedStepId, setSelectedStepId] = useState<string | null>(null);

  useEffect(() => {
    if (!isPlaying || duration <= 0 || !onTimeChange) return;
    const interval = setInterval(() => {
      const next = currentTime + 0.5;
      if (next >= duration) {
        onTimeChange(duration);
        setIsPlaying(false);
      } else {
        onTimeChange(next);
      }
    }, 500);
    return () => clearInterval(interval);
  }, [isPlaying, currentTime, duration, onTimeChange]);

  // Build unified timeline events
  const timelineEvents = useMemo((): TimelineEvent[] => {
    const events: TimelineEvent[] = [];

    // Add transcript segments
    transcriptSegments.forEach((seg, idx) => {
      events.push({
        id: `transcript-${idx}`,
        type: "transcript",
        timestamp: seg.start,
        end_timestamp: seg.end,
        data: seg,
      });
    });

    // Add frames
    frames.forEach((frame) => {
      events.push({
        id: `frame-${frame.frame_index}`,
        type: "frame",
        timestamp: frame.timestamp_seconds,
        data: frame,
      });
    });

    // Add workflow steps
    workflowSteps.forEach((step) => {
      events.push({
        id: `step-${step.step_id}`,
        type: "step",
        timestamp: step.start_timestamp,
        end_timestamp: step.end_timestamp ?? undefined,
        data: step,
        step_id: step.step_id,
      });
    });

    // Sort by timestamp
    events.sort((a, b) => a.timestamp - b.timestamp);
    return events;
  }, [workflowSteps, transcriptSegments, frames]);

  // Get evidence indicator for a step
  const getEvidenceIndicator = useCallback((step: WorkflowStep): EvidenceIndicator => {
    if (step.evidence_completeness === "conflicting") {
      return CONFLICTING_EVIDENCE_INDICATOR;
    }
    return EVIDENCE_INDICATORS[step.evidence_type] ?? DEFAULT_EVIDENCE_INDICATOR;
  }, []);

  // Get action type indicator
  const getActionTypeIndicator = useCallback((step: WorkflowStep): EvidenceIndicator => {
    const indicators: Record<ActionType, EvidenceIndicator> = {
      explicit_audio: { type: "audio", label: "Explicit (Audio)", color: "bg-blue-600", tooltip: "Speaker explicitly instructed this action" },
      explicit_visual: { type: "visual", label: "Explicit (Visual)", color: "bg-green-600", tooltip: "Action clearly visible in frame analysis" },
      corroborated: { type: "both", label: "Corroborated", color: "bg-teal-600", tooltip: "Both audio and visual evidence agree" },
      inferred: { type: "inferred", label: "Inferred", color: "bg-amber-600", tooltip: "Reasonable inference from context" },
      uncertain: { type: "uncertain", label: "Uncertain", color: "bg-orange-600", tooltip: "Conflicting or missing evidence" },
    };
    return indicators[step.action_type] || indicators.uncertain;
  }, []);

  const handleSeek = useCallback((time: number) => {
    if (onTimeChange) {
      onTimeChange(Math.max(0, Math.min(duration, time)));
    }
  }, [onTimeChange, duration]);

  const handleStepClick = useCallback((step: WorkflowStep) => {
    setSelectedStepId(step.step_id);
    if (onStepSelect) {
      onStepSelect(step);
    }
    if (step.start_timestamp >= 0) {
      handleSeek(step.start_timestamp);
    }
  }, [onStepSelect, handleSeek]);

  const handleTimelineClick = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const percent = (e.clientX - rect.left) / rect.width;
    const seekTime = percent * duration;
    handleSeek(seekTime);
  }, [duration, handleSeek]);

  const handlePrevStep = useCallback(() => {
    const sortedSteps = [...workflowSteps].sort((a, b) => a.step_number - b.step_number);
    if (sortedSteps.length === 0) return;
    const rawIndex = sortedSteps.findIndex((s) => s.step_id === selectedStepId);
    const currentIndex = rawIndex >= 0 ? rawIndex : 0;
    const prevStep = sortedSteps[Math.max(0, currentIndex - 1)];
    if (prevStep) {
      handleStepClick(prevStep);
    }
  }, [workflowSteps, selectedStepId, handleStepClick]);

  const handleNextStep = useCallback(() => {
    const sortedSteps = [...workflowSteps].sort((a, b) => a.step_number - b.step_number);
    if (sortedSteps.length === 0) return;
    const rawIndex = sortedSteps.findIndex((s) => s.step_id === selectedStepId);
    const nextIndex = rawIndex >= 0 ? Math.min(sortedSteps.length - 1, rawIndex + 1) : 0;
    const nextStep = sortedSteps[nextIndex];
    if (nextStep) {
      handleStepClick(nextStep);
    }
  }, [workflowSteps, selectedStepId, handleStepClick]);

  const progress = duration > 0 ? (currentTime / duration) * 100 : 0;

  return (
    <div className="space-y-4">
      {/* Timeline Track */}
      <div className="relative">
        <div
          className="relative h-24 bg-white/[0.04] rounded-lg border border-white/10 overflow-hidden cursor-pointer"
          onClick={handleTimelineClick}
          role="slider"
          aria-label="Timeline"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={currentTime}
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") handleSeek(currentTime - 5);
            if (e.key === "ArrowRight") handleSeek(currentTime + 5);
          }}
        >
          {/* Transcript segments */}
          {timelineEvents
            .filter(e => e.type === "transcript")
            .map((event) => {
              const seg = event.data as TranscriptSegment;
              const left = duration > 0 ? (seg.start / duration) * 100 : 0;
              const width = duration > 0 ? ((seg.end - seg.start) / duration) * 100 : 0;
              return (
                <div
                  key={event.id}
                  className="absolute top-1 h-4 bg-blue-500/30 border border-blue-500/50 rounded"
                  style={{ left: `${left}%`, width: `${Math.max(1, width)}%` }}
                  title={`Transcript: ${seg.text.substring(0, 50)}...`}
                />
              );
            })}

          {/* Frames */}
          {timelineEvents
            .filter(e => e.type === "frame")
            .map((event) => {
              const frame = event.data as Frame;
              const left = duration > 0 ? (frame.timestamp_seconds / duration) * 100 : 0;
              return (
                <div
                  key={event.id}
                  className="absolute top-6 w-1 h-10 bg-green-500/50 border-l-2 border-green-500 rounded-l"
                  style={{ left: `${left}%` }}
                  title={`Frame ${frame.frame_index} at ${formatTime(frame.timestamp_seconds)}`}
                />
              );
            })}

          {/* Workflow steps */}
          {timelineEvents
            .filter(e => e.type === "step")
            .map((event) => {
              const step = event.data as WorkflowStep;
              const left = duration > 0 ? (step.start_timestamp / duration) * 100 : 0;
              const width = duration > 0 && step.end_timestamp
                ? ((step.end_timestamp - step.start_timestamp) / duration) * 100
                : 2;
              const indicator = getEvidenceIndicator(step);
              const isSelected = selectedStepId === step.step_id;
              return (
                <div
                  key={event.id}
                  className={cn(
                    "absolute top-11 h-8 rounded cursor-pointer transition-all",
                    "border-2",
                    isSelected
                      ? "border-teal-500 shadow-lg scale-105 z-10"
                      : "border-transparent hover:border-teal-300",
                    indicator.color
                  )}
                  style={{
                    left: `${left}%`,
                    width: `${Math.max(2, width)}%`,
                  }}
                  role="button"
                  tabIndex={0}
                  aria-label={`Jump to Step ${step.step_number}: ${step.action_title}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleStepClick(step);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      e.stopPropagation();
                      handleStepClick(step);
                    }
                  }}
                  title={`${step.step_number}. ${step.action_title}`}
                >
                  <span className="absolute left-1 top-1/2 -translate-y-1/2 text-[10px] font-mono text-white/90">
                    {step.step_number}
                  </span>
                </div>
              );
            })}

          {/* Current time indicator */}
          {duration > 0 && (
            <div
              className="absolute top-0 h-full w-px bg-indigo-500 pointer-events-none"
              style={{ left: `${progress}%` }}
            />
          )}
        </div>

        {/* Time labels */}
        <div className="flex justify-between text-[10px] text-muted mt-1 font-mono">
          <span>{formatTime(0)}</span>
          <span>{formatTime(currentTime)}</span>
          <span>{formatTime(duration)}</span>
        </div>
      </div>

      {/* Playback Controls */}
      <div className="flex items-center justify-center gap-4">
        <button
          className="p-2 rounded-lg bg-muted hover:bg-muted/80 transition-colors"
          onClick={handlePrevStep}
          disabled={!selectedStepId}
          aria-label="Previous step"
          title="Previous evidence"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>

        <button
          className="p-3 rounded-full bg-indigo-500 text-white hover:bg-indigo-600 transition-colors"
          onClick={() => setIsPlaying(!isPlaying)}
          aria-label={isPlaying ? "Pause" : "Play"}
        >
          {isPlaying ? <Pause className="h-5 w-5" /> : <Play className="h-5 w-5" />}
        </button>

        <button
          type="button"
          className="p-2 rounded-lg border border-white/10 bg-white/5 hover:bg-white/10 disabled:opacity-40 transition-colors"
          onClick={handleNextStep}
          disabled={workflowSteps.length === 0}
          aria-label="Next step"
          title="Next evidence"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
      </div>

      {/* Evidence Indicators Legend */}
      <div className="flex flex-wrap gap-2">
        {Object.entries(EVIDENCE_INDICATORS).map(([key, indicator]) => (
          <span
            key={key}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/5 px-2.5 py-1 text-xs font-mono text-foreground/85"
            title={indicator.tooltip}
          >
            <span className={cn("h-2 w-2 rounded-full", indicator.color)} aria-hidden="true" />
            {indicator.label}
          </span>
        ))}
      </div>

      {/* Selected Step Detail */}
      {selectedStepId && (
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4">
          {(() => {
            const step = workflowSteps.find(s => s.step_id === selectedStepId);
            if (!step) return null;

            const evidenceIndicator = getEvidenceIndicator(step);
            const actionIndicator = getActionTypeIndicator(step);

            return (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-sm text-indigo-300">Step {step.step_number}</span>
                    <h4 className="font-medium text-foreground">{step.action_title}</h4>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="inline-flex items-center gap-1 rounded border border-white/15 bg-white/5 px-2 py-0.5 text-xs font-mono text-foreground/85">
                      <span className={cn("h-1.5 w-1.5 rounded-full", evidenceIndicator.color)} />
                      {evidenceIndicator.label}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded border border-white/15 bg-white/5 px-2 py-0.5 text-xs font-mono text-foreground/85">
                      <span className={cn("h-1.5 w-1.5 rounded-full", actionIndicator.color)} />
                      {actionIndicator.label}
                    </span>
                  </div>
                </div>

                {step.uncertainty_explanation && (
                  <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 p-3 text-sm text-amber-200">
                    <strong>Uncertainty: </strong>
                    {step.uncertainty_explanation}
                  </div>
                )}

                {(Boolean(step.missing_evidence?.length) || Boolean(step.contradictory_evidence?.length)) && (
                  <div className="rounded-lg bg-red-500/10 border border-red-500/30 p-3 text-sm text-red-200 space-y-1">
                    {step.missing_evidence?.map((m, i) => (
                      <div key={i} className="flex items-center gap-1.5">
                        <span className="text-amber-400">⚠</span>
                        <span>Missing: {m}</span>
                      </div>
                    ))}
                    {step.contradictory_evidence?.map((c, i) => (
                      <div key={i} className="flex items-center gap-1.5">
                        <span className="text-red-400">✗</span>
                        <span>Contradiction: {c}</span>
                      </div>
                    ))}
                  </div>
                )}

                <div className="grid grid-cols-2 gap-4 text-sm">
                  <div>
                    <p className="text-muted">Timestamp</p>
                    <p className="font-mono text-foreground">{formatTime(step.start_timestamp)} - {step.end_timestamp !== null ? formatTime(step.end_timestamp) : "?"}</p>
                  </div>
                  <div>
                    <p className="text-muted">Confidence</p>
                    <p className="font-mono capitalize text-foreground">{step.confidence_level}</p>
                  </div>
                </div>

                {step.detailed_instructions && (
                  <div className="pt-2 border-t border-white/10">
                    <p className="text-muted text-xs uppercase tracking-wider mb-1">Instructions</p>
                    <p className="text-sm text-foreground/90">{step.detailed_instructions}</p>
                  </div>
                )}

                {step.expected_result && (
                  <div className="pt-2 border-t border-white/10">
                    <p className="text-muted text-xs uppercase tracking-wider mb-1">Expected Result</p>
                    <p className="text-sm text-foreground/90">{step.expected_result}</p>
                  </div>
                )}

                {(Boolean(step.transcript_evidence?.length) || Boolean(step.screenshot_evidence?.length)) && (
                  <div className="pt-2 border-t border-white/10">
                    <p className="text-muted text-xs uppercase tracking-wider mb-1.5">Evidence References</p>
                    <div className="flex flex-wrap gap-2">
                      {step.transcript_evidence?.slice(0, 3).map((t, i) => (
                        <span key={`transcript-${i}`} className="px-2 py-0.5 bg-blue-500/15 border border-blue-500/30 text-blue-200 rounded text-xs">
                          Audio: {t.substring(0, 40)}{t.length > 40 ? "…" : ""}
                        </span>
                      ))}
                      {step.screenshot_evidence?.slice(0, 3).map((s, i) => (
                        <span key={`screenshot-${i}`} className="px-2 py-0.5 bg-emerald-500/15 border border-emerald-500/30 text-emerald-200 rounded text-xs font-mono">
                          {s}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            );
          })()}
        </div>
      )}
    </div>
  );
}

// Import ActionType for the action indicator
type ActionType = "explicit_audio" | "explicit_visual" | "corroborated" | "inferred" | "uncertain";