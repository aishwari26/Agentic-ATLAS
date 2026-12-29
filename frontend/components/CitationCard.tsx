"use client";

import type { CitationCardData } from "@/lib/chatStream";

interface CitationCardProps {
  citation: CitationCardData;
  index: number;
  highlighted?: boolean;
  onCopyId?: (chunkId: string) => void;
}

function getDepartmentStyle(title: string): {
  label: string;
  pillClass: string;
  dotClass: string;
} {
  const upper = title.toUpperCase();
  if (upper.startsWith("HR-") || upper.includes("LEAVE") || upper.includes("HANDBOOK")) {
    return {
      label: "HR",
      pillClass: "border-rose-400/30 bg-rose-500/15 text-rose-300",
      dotClass: "bg-rose-400",
    };
  }
  if (upper.startsWith("IT-") || upper.includes("PASSWORD") || upper.includes("NETWORK")) {
    return {
      label: "IT",
      pillClass: "border-cyan-400/30 bg-cyan-500/15 text-cyan-300",
      dotClass: "bg-cyan-400",
    };
  }
  if (upper.startsWith("FIN-") || upper.includes("TRAVEL") || upper.includes("INVOICE") || upper.includes("TAX")) {
    return {
      label: "FIN",
      pillClass: "border-amber-400/30 bg-amber-500/15 text-amber-300",
      dotClass: "bg-amber-400",
    };
  }
  return {
    label: "DOC",
    pillClass: "border-slate-500/30 bg-slate-500/15 text-slate-300",
    dotClass: "bg-slate-400",
  };
}

export function CitationCard({
  citation,
  index,
  highlighted = false,
  onCopyId,
}: CitationCardProps) {
  const dept = getDepartmentStyle(citation.title);
  const sectionLabel = citation.section.toLowerCase().startsWith("section ")
    ? citation.section
    : `Section ${citation.section}`;

  return (
    <div
      className={`group relative overflow-hidden rounded-xl border p-3.5 text-xs transition-all duration-200 ${
        highlighted
          ? "border-accent/80 bg-accent/10 shadow-[0_0_24px_-6px_var(--accent-glow)] ring-1 ring-accent/40"
          : "border-slate-700/60 bg-slate-900/60 hover:border-slate-500/70 hover:bg-slate-900/90"
      }`}
    >
      {highlighted && (
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent to-transparent" />
      )}

      <div className="flex items-start gap-2.5">
        <span
          className={`inline-flex h-6 min-w-6 shrink-0 items-center justify-center rounded-md px-1.5 font-mono text-[10px] font-bold transition-colors ${
            highlighted
              ? "bg-accent text-slate-950"
              : "border border-slate-600/70 bg-slate-800/90 text-slate-200"
          }`}
        >
          {String(index).padStart(2, "0")}
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span
              className={`inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold tracking-wide ${dept.pillClass}`} > <span className={`h-1 w-1 rounded-full ${dept.dotClass}`} />
              {dept.label}
            </span>
            <p className="truncate font-semibold text-slate-100" title={citation.title}>
              {citation.title}
            </p>
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-slate-400">
            {sectionLabel}
          </p>
        </div>
      </div>

      <div className="mt-3 flex items-center justify-between gap-2 border-t border-slate-800/90 pt-2 text-[10px] text-slate-400">
        {citation.page != null ? (
          <span className="inline-flex items-center gap-1 rounded-md border border-slate-700/70 bg-slate-800/70 px-1.5 py-0.5 font-medium text-slate-300">
            <svg
              className="h-3 w-3 text-slate-400"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.8}
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z"
              />
            </svg>
            p.{citation.page}
          </span>
        ) : (
          <span />
        )}

        {citation.chunk_id && (
          <button
            type="button"
            title={`Copy chunk ID: ${citation.chunk_id}`}
            onClick={() => onCopyId?.(citation.chunk_id!)}
            className="inline-flex items-center gap-1 rounded-md border border-slate-700/70 bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-400 transition-colors hover:border-accent/50 hover:text-accent"
          >
            <span>#{citation.chunk_id.slice(0, 8)}</span>
            <svg
              className="h-2.5 w-2.5 opacity-70"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
              />
            </svg>
          </button>
        )}
      </div>
    </div>
  );
}
