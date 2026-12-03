"""FastAPI HTTP server for document ingestion, management, and RAG Q&A."""

import logging
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import Settings
from backend.schemas import (
    ChatRequest,
    ChatResponse,
    DocumentInfo,
    SwitchWorkspaceRequest,
    UploadResponse,
    WorkspaceStatus,
)
from backend.service import RAGService

logger = logging.getLogger("ragquest.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    service = RAGService(cfg)

    app = FastAPI(
        title="RAGQuest API",
        description="Multi-source document ingestion, hybrid vector/BM25 retrieval, and citation-verified Q&A API.",
        version="1.0.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_service() -> RAGService:
        return service

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/workspace", response_model=WorkspaceStatus)
    def workspace_status(svc: RAGService = Depends(get_service)) -> WorkspaceStatus:
        return svc.get_workspace_status()

    @app.post("/api/workspace/switch", response_model=WorkspaceStatus)
    def switch_workspace(
        body: SwitchWorkspaceRequest,
        svc: RAGService = Depends(get_service),
    ) -> WorkspaceStatus:
        try:
            return svc.switch_workspace(body.target)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/index/rebuild", response_model=WorkspaceStatus)
    def rebuild_index(svc: RAGService = Depends(get_service)) -> WorkspaceStatus:
        try:
            return svc.rebuild_index()
        except Exception as exc:
            logger.exception("Index rebuild failed")
            raise HTTPException(status_code=500, detail=f"Index rebuild failed: {exc}") from exc

    @app.get("/api/documents", response_model=list[DocumentInfo])
    def list_documents(svc: RAGService = Depends(get_service)) -> list[DocumentInfo]:
        return svc.list_documents()

    @app.post("/api/documents/upload", response_model=UploadResponse)
    async def upload_documents(
        svc: RAGService = Depends(get_service),
        files: list[UploadFile] = File(...),
    ) -> UploadResponse:
        if not files:
            raise HTTPException(status_code=400, detail="Please select at least one file to upload.")

        payload: list[tuple[str, bytes]] = []
        for upload in files:
            data = await upload.read()
            payload.append((upload.filename or "document.txt", data))

        try:
            return svc.save_uploads(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Document upload failed")
            raise HTTPException(status_code=500, detail=f"Upload processing failed: {exc}") from exc

    @app.delete("/api/documents/{relative_path:path}", response_model=WorkspaceStatus)
    def delete_document(
        relative_path: str,
        svc: RAGService = Depends(get_service),
    ) -> WorkspaceStatus:
        try:
            return svc.delete_document(relative_path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Document deletion failed")
            raise HTTPException(status_code=500, detail=f"Delete failed: {exc}") from exc

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(
        body: ChatRequest,
        svc: RAGService = Depends(get_service),
    ) -> ChatResponse:
        try:
            return svc.answer_question(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            msg = str(exc)
            if "401" in msg or "invalid_api_key" in msg.lower() or "authentication" in msg.lower():
                raise HTTPException(
                    status_code=401,
                    detail="LLM authentication failed. Verify your API key and provider settings.",
                ) from exc
            if "429" in msg or "rate" in msg.lower():
                raise HTTPException(
                    status_code=429,
                    detail="LLM rate limit reached. Please retry shortly.",
                ) from exc
            logger.exception("Chat inference failed")
            raise HTTPException(status_code=502, detail=f"Failed to generate answer: {msg}") from exc

    # Serve compiled frontend bundle when present
    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found.")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(dist_dir.resolve())):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app


app = create_app()
