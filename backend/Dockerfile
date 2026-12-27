FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY openskydive_test_backend ./openskydive_test_backend
RUN pip install --no-cache-dir .

EXPOSE 8080
CMD ["openskydive-backend"]
