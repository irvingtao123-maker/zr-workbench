FROM registry-1.docker.io/library/python:3.13-slim-bookworm@sha256:1cbf5090b131eace73aff87e4e5d3d27900ee5ffbe8d61fa2ede4bd6e231c7cf
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng ca-certificates && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 workbench && useradd --uid 10001 --gid 10001 --no-create-home workbench && install -d -o workbench -g workbench -m 0700 /data /grants
WORKDIR /app
COPY analysis.py server.py gateway.py business.py entrypoint.py space_sync.py ai_drafts.py workflow.py ledger_extract.py office_ingest.py ocr.py managed_space.py managed_workflow.py case_nodes.py ./
COPY project_journal.py review_anchor.py investigation.py reconciliation.py deliveries.py model_permissions.py managed_folders.py folder_extraction.py ./
COPY asset_agent.py asset_discovery.py asset_model.py asset_public_research.py legal_register.py ./
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "entrypoint.py"]
