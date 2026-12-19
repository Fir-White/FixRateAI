FROM node:24-bookworm-slim@sha256:dc26ae92c9fb15cf6b1d63e20f0944b2efe0f115b20e00be48fb23fceb061c54 AS web
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts
COPY frontend/ ./
COPY tests/web/ /build/tests/web/
COPY tests/fixtures/web/ /build/tests/fixtures/web/
ENV VITE_DEMO_MODE=false
RUN npm run build

FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend:/app
ENV PIP_DEFAULT_TIMEOUT=300 PIP_RETRIES=20
WORKDIR /app
COPY requirements.txt requirements-solver.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 300 --retries 20 -r requirements.txt
COPY backend/ backend/
COPY ml_service/ ml_service/
COPY database/ database/
COPY data/customer/ data/customer/
COPY data/demo/ data/demo/
COPY data/presentation/ data/presentation/
COPY data/models/ data/models/
COPY data/manifests/rag_corpus_manifest.json data/manifests/
COPY docs/analysis/rag_corpus/manual_vkt7_readout.md \
     docs/analysis/rag_corpus/reg_automation_cabinet.md \
     docs/analysis/rag_corpus/reg_itp_gauges.md \
     docs/analysis/rag_corpus/stp_manifold_pressurization.md \
     docs/analysis/rag_corpus/tk_mesh_filter_cleaning.md \
     docs/analysis/rag_corpus/
COPY scripts/start_backend.py scripts/start_backend.py
COPY --from=web /build/frontend/dist frontend/dist
RUN useradd --create-home --uid 10001 fixrate && mkdir -p /app/var/photos /app/var/private && chown -R fixrate:fixrate /app/var
ARG SOURCE_REVISION=unknown
LABEL org.opencontainers.image.revision=${SOURCE_REVISION}
ENV FIXRATE_SOURCE_REVISION=${SOURCE_REVISION}
USER fixrate
RUN --network=none python -c "from ml_service.app.rag import RAGService; service = RAGService.create_with_frozen_corpus(); assert service.index.documents, 'Empty frozen RAG corpus'"
EXPOSE 8000
CMD ["python", "scripts/start_backend.py", "--migrate", "--host", "0.0.0.0"]
