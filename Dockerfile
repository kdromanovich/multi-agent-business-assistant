FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml constraints.txt README.md LICENSE ./
COPY app ./app
RUN pip install --no-cache-dir -c constraints.txt . \
    && useradd --create-home assistant \
    && mkdir /app/data \
    && chown assistant:assistant /app/data
USER assistant
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
