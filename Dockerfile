FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY . .
ENV PORT=5000
CMD ["gunicorn", "--chdir", "backend", "server:app", "--bind", "0.0.0.0:5000"]
