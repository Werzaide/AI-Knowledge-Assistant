FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home assistant && mkdir -p /app/data && chown assistant /app/data
COPY app ./app
COPY static ./static
COPY --from=web /web/dist ./frontend/dist
USER assistant
ENV DATABASE_PATH=/app/data/knowledge.db
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
