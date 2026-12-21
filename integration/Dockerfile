FROM registry-1.docker.io/library/python:3.13-slim-bookworm@sha256:1cbf5090b131eace73aff87e4e5d3d27900ee5ffbe8d61fa2ede4bd6e231c7cf
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng ca-certificates && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 workbench && useradd --uid 10001 --gid 10001 --no-create-home workbench && install -d -o workbench -g workbench -m 0700 /data /grants
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei antiword catdoc libtiff-tools && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir reportlab==4.4.10
WORKDIR /app
COPY analysis.py server.py gateway.py business.py entrypoint.py space_sync.py ai_drafts.py workflow.py ledger_extract.py office_ingest.py ocr.py managed_space.py managed_workflow.py case_nodes.py ./
COPY project_journal.py project_work.py project_reports.py review_anchor.py investigation.py reconciliation.py deliveries.py model_permissions.py managed_folders.py folder_extraction.py ./
COPY milestone_casework.py fund_flows.py ./
COPY project_facts.py asset_property.py case_sources.py project_scope.py project_task_data.py ./
COPY file_classification.py archive_auto.py archive_signals.py archive-taxonomy.json case_catalog.py claim_progress.py claim_steps.py asset_parity.py case_redact.py ./
COPY asset_agent.py asset_discovery.py discovery_pages.py asset_model.py asset_public_research.py legal_register.py material_intake.py ./
COPY asset_alerts.py ./
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "entrypoint.py"]
