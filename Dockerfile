FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY config ./config
COPY scripts ./scripts
COPY data ./data
RUN python scripts/seed_demo_db.py
ENV DATA_DIR=/srv/data
EXPOSE 8000
# Scale out with more workers (or more containers) once MEMORY_DB_URL points at Postgres.
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
