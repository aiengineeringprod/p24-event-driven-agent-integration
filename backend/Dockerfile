FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml .
COPY app ./app
RUN pip install --no-cache-dir .

FROM base AS test
COPY tests ./tests
COPY --from=eval_src . /eval
RUN pip install --no-cache-dir '.[test,azure]'
CMD ["pytest", "-q"]

FROM base AS runtime
RUN useradd --create-home service
USER service
EXPOSE 8000
CMD ["uvicorn", "app.__main__:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
