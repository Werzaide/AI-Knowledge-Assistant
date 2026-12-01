FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home assistant && mkdir -p /app/data && chown assistant /app/data
COPY app ./app
COPY static ./static
USER assistant
ENV DATABASE_PATH=/app/data/knowledge.db
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
