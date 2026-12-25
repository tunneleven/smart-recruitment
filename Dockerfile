FROM python:3.11-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
# EXT-OCR — Tesseract và gói tiếng Việt để đọc CV ảnh (gói tiếng Anh đi kèm).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-vie \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml alembic.ini ./
COPY admin/ admin/
COPY api/ api/
COPY app/ app/
COPY core/ core/
COPY eval/ eval/
COPY labeling/ labeling/
COPY migrations/ migrations/
COPY prompts/ prompts/
COPY schemas/ schemas/
COPY scripts/ scripts/
COPY data/skills/skills.yaml defaults/skills.yaml
RUN pip install --no-cache-dir .
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
