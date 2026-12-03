import { useState } from "react";
import { ChevronDown, ChevronUp, FileCheck2 } from "lucide-react";
import type { Citation } from "../types/rag";

interface CitationPanelProps {
  citations: Citation[];
}

export function CitationPanel({ citations }: CitationPanelProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);

  if (!citations.length) return null;

  return (
    <div className="citations-section" aria-label="Source citations">
      <div className="citations-header">
        <span>
          <FileCheck2
            size={14}
            aria-hidden="true"
            style={{ verticalAlign: "-2px", marginRight: "0.35rem" }}
          />
          Sources Cited ({citations.length})
        </span>
      </div>

      <div className="citations-grid">
        {citations.map((citation) => {
          const isExpanded = expandedId === citation.id;
          const preview =
            citation.excerpt.length > 165 && !isExpanded
              ? `${citation.excerpt.slice(0, 162)}...`
              : citation.excerpt;

          return (
            <button
              key={citation.id}
              type="button"
              className={`citation-card ${isExpanded ? "expanded" : ""}`}
              aria-expanded={isExpanded}
              onClick={() => setExpandedId(isExpanded ? null : citation.id)}
            >
              <div className="citation-top">
                <span className="citation-title">
                  <span className="citation-index">{citation.index}</span>
                  <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>
                    {citation.filename}
                  </span>
                </span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
                  <span className="badge">{citation.source_type}</span>
                  {isExpanded ? (
                    <ChevronUp size={14} aria-hidden="true" />
                  ) : (
                    <ChevronDown size={14} aria-hidden="true" />
                  )}
                </span>
              </div>

              <span className="citation-locator">
                Locator: {citation.locator}
                {citation.score > 0 ? ` · Score: ${citation.score.toFixed(3)}` : ""}
              </span>

              <p className="citation-excerpt">{preview}</p>
            </button>
          );
        })}
      </div>
    </div>
  );
}
