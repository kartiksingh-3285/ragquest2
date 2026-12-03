import { useEffect, useMemo, useRef, useState } from "react";
import {
  FileText,
  FolderOpen,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import type { DocumentInfo, UploadFileResult, WorkspaceStatus } from "../types/rag";

interface DocumentSidebarProps {
  workspace: WorkspaceStatus | null;
  documents: DocumentInfo[];
  loading: boolean;
  uploading: boolean;
  isOpen: boolean;
  onCloseMobile: () => void;
  onUploadFiles: (files: File[]) => Promise<UploadFileResult[]>;
  onDeleteDocument: (relativePath: string) => Promise<void>;
  onSwitchWorkspace: (target: "uploads" | "sample") => Promise<void>;
  onRebuildIndex: () => Promise<void>;
}

const ACCEPTED_EXTENSIONS =
  ".pdf,.docx,.md,.txt,.log,.json,.jsonl,.csv,.tsv,.xlsx,.xls,.db,.sqlite,.yaml,.yml";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function DocumentSidebar({
  workspace,
  documents,
  loading,
  uploading,
  isOpen,
  onCloseMobile,
  onUploadFiles,
  onDeleteDocument,
  onSwitchWorkspace,
  onRebuildIndex,
}: DocumentSidebarProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [dragging, setDragging] = useState(false);
  const [uploadFeedback, setUploadFeedback] = useState<{
    kind: "info" | "error";
    text: string;
  } | null>(null);
  const [pendingDelete, setPendingDelete] = useState<DocumentInfo | null>(null);
  const [deleting, setDeleting] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const deleteDialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = deleteDialogRef.current;
    if (!dialog) return;
    if (pendingDelete && !dialog.open) {
      dialog.showModal();
    } else if (!pendingDelete && dialog.open) {
      dialog.close();
    }
  }, [pendingDelete]);

  const filteredDocs = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    if (!q) return documents;
    return documents.filter(
      (doc) =>
        doc.name.toLowerCase().includes(q) ||
        doc.source_type.toLowerCase().includes(q) ||
        doc.relative_path.toLowerCase().includes(q)
    );
  }, [documents, searchTerm]);

  async function handleFiles(fileList: FileList | File[]) {
    const files = Array.from(fileList);
    if (files.length === 0) return;
    setUploadFeedback(null);
    try {
      const results = await onUploadFiles(files);
      const uploadedCount = results.filter((r) => r.status === "uploaded").length;
      const skipped = results.filter((r) => r.status === "skipped");
      if (skipped.length > 0) {
        const reasons = skipped.map((s) => `${s.filename}: ${s.reason ?? "skipped"}`).join("; ");
        setUploadFeedback({
          kind: uploadedCount > 0 ? "info" : "error",
          text: `Uploaded ${uploadedCount} file(s). Skipped ${skipped.length}: ${reasons}`,
        });
      } else {
        setUploadFeedback({
          kind: "info",
          text: `Indexed ${uploadedCount} document(s) successfully.`,
        });
      }
    } catch (err) {
      setUploadFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to upload files.",
      });
    } finally {
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    setDeleting(true);
    try {
      await onDeleteDocument(pendingDelete.relative_path);
      setUploadFeedback({
        kind: "info",
        text: `Removed ${pendingDelete.name} and updated the index.`,
      });
      setPendingDelete(null);
    } catch (err) {
      setUploadFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to delete document.",
      });
    } finally {
      setDeleting(false);
    }
  }

  return (
    <>
      <aside
        id="document-sidebar"
        className={`sidebar ${isOpen ? "open" : ""}`}
        aria-label="Documents and knowledge base"
      >
        <div className="sidebar-header-row">
          <h2 className="section-heading">Knowledge Base</h2>
          <div style={{ display: "flex", gap: "0.35rem" }}>
            <button
              type="button"
              className="btn btn-icon"
              onClick={() => void onRebuildIndex()}
              disabled={loading || uploading}
              aria-label="Rebuild vector and BM25 index"
            >
              <RefreshCw size={15} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="btn btn-icon mobile-only"
              onClick={onCloseMobile}
              aria-label="Close document panel"
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </div>

        {workspace?.sample_dataset_available && (
          <div className="workspace-switcher" role="group" aria-label="Workspace dataset source">
            <button
              type="button"
              className={`switch-btn ${workspace.active_source === "uploads" ? "active" : ""}`}
              onClick={() => void onSwitchWorkspace("uploads")}
              disabled={loading || uploading}
            >
              My Uploads
            </button>
            <button
              type="button"
              className={`switch-btn ${workspace.active_source === "sample" ? "active" : ""}`}
              onClick={() => void onSwitchWorkspace("sample")}
              disabled={loading || uploading}
            >
              Sample Dataset
            </button>
          </div>
        )}

        <div
          className={`dropzone ${dragging ? "dragging" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (e.dataTransfer.files.length > 0) {
              void handleFiles(e.dataTransfer.files);
            }
          }}
        >
          <Upload size={22} aria-hidden="true" />
          <p className="dropzone-title">
            {uploading ? "Ingesting & embedding documents..." : "Drop documents here"}
          </p>
          <p className="dropzone-hint">
            PDF, DOCX, MD, TXT, CSV, XLSX, JSON, JSONL, LOG, SQLite (max{" "}
            {workspace?.max_upload_mb ?? 25} MB)
          </p>
          <input
            ref={fileInputRef}
            id="file-upload-input"
            type="file"
            multiple
            accept={ACCEPTED_EXTENSIONS}
            className="visually-hidden"
            disabled={uploading}
            onChange={(e) => {
              if (e.target.files) void handleFiles(e.target.files);
            }}
          />
          <label htmlFor="file-upload-input" className="btn btn-primary">
            <FolderOpen size={15} aria-hidden="true" />
            <span>{uploading ? "Uploading..." : "Select Files"}</span>
          </label>
        </div>

        {uploadFeedback && (
          <div
            className={`banner ${
              uploadFeedback.kind === "error" ? "banner-error" : "banner-info"
            }`}
            role={uploadFeedback.kind === "error" ? "alert" : "status"}
          >
            <span>{uploadFeedback.text}</span>
            <button
              type="button"
              className="btn btn-icon"
              style={{ minHeight: "26px", minWidth: "26px", padding: "2px" }}
              onClick={() => setUploadFeedback(null)}
              aria-label="Dismiss notification"
            >
              <X size={13} aria-hidden="true" />
            </button>
          </div>
        )}

        <div className="stats-grid" aria-label="Index statistics">
          <div className="stat-card">
            <span className="stat-value">{workspace?.stats.total_files ?? documents.length}</span>
            <span className="stat-label">Files</span>
          </div>
          <div className="stat-card">
            <span className="stat-value">{workspace?.stats.chunks_indexed ?? 0}</span>
            <span className="stat-label">Chunks</span>
          </div>
          <div className="stat-card">
            <span className="stat-value">{workspace?.stats.tables_indexed ?? 0}</span>
            <span className="stat-label">Tables</span>
          </div>
        </div>

        <div role="search">
          <form
            className="search-box"
            onSubmit={(e) => {
              e.preventDefault();
            }}
          >
            <label htmlFor="doc-search" className="visually-hidden">
              Filter indexed documents
            </label>
            <Search size={15} className="search-icon" aria-hidden="true" />
            <input
              id="doc-search"
              name="q"
              type="search"
              className="search-input"
              placeholder="Filter documents..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />
          </form>
        </div>

        {filteredDocs.length === 0 ? (
          <div className="stat-card" style={{ textAlign: "center", padding: "1rem" }}>
            <p className="dropzone-hint">
              {documents.length === 0
                ? "No documents uploaded yet. Upload files above or switch to the sample dataset."
                : "No documents match your filter."}
            </p>
          </div>
        ) : (
          <ul className="doc-list">
            {filteredDocs.map((doc) => (
              <li key={doc.relative_path} className="doc-card">
                <div className="doc-meta-wrap">
                  <p className="doc-name" title={doc.relative_path}>
                    <FileText
                      size={13}
                      aria-hidden="true"
                      style={{ verticalAlign: "-2px", marginRight: "0.35rem" }}
                    />
                    {doc.name}
                  </p>
                  <p className="doc-sub">
                    <span className="badge">{doc.source_type}</span>
                    <span>{formatBytes(doc.size_bytes)}</span>
                    {doc.chunk_count > 0 && <span>{doc.chunk_count} chunks</span>}
                  </p>
                </div>

                {doc.deletable && (
                  <button
                    type="button"
                    className="btn btn-icon"
                    aria-label={`Delete ${doc.name}`}
                    onClick={() => setPendingDelete(doc)}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </aside>

      <dialog
        ref={deleteDialogRef}
        aria-labelledby="delete-dialog-title"
        onClose={() => setPendingDelete(null)}
      >
        <div className="dialog-inner">
          <h1 id="delete-dialog-title" className="dialog-title">
            Delete document?
          </h1>
          <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: "0.92rem" }}>
            Removing <strong>{pendingDelete?.name}</strong> will delete it from your uploads and
            rebuild the search index.
          </p>
          <div className="dialog-actions">
            <button
              type="button"
              className="btn"
              autoFocus
              disabled={deleting}
              onClick={() => setPendingDelete(null)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={deleting}
              onClick={() => void confirmDelete()}
            >
              {deleting ? "Deleting..." : "Delete"}
            </button>
          </div>
        </div>
      </dialog>
    </>
  );
}
