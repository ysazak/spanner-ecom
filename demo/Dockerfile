FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 MODEL_DIR=/app/model
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "gunicorn>=23,<26"
# Put the embedding model in the image, so the app starts faster.
COPY embedder.py .
RUN python -c "import embedder; embedder.Embedder()"
COPY . .
RUN useradd --create-home app
USER app
CMD exec gunicorn --bind "0.0.0.0:${PORT:-8080}" --workers 1 --threads 16 --timeout 120 app:app
