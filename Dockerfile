FROM python:3.11-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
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
