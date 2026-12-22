FROM python:3.12-slim AS base

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir --only-binary=Pillow,pillow-heif -r requirements.txt

# Include core/, models/ and Alembic as those PRs land; filter local files
# through .dockerignore rather than maintaining a list of source folders.
COPY . .

FROM base AS test

RUN pip install --no-cache-dir -r requirements-test.txt
CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"]

FROM base AS runtime

EXPOSE 8000

CMD ["python", "run_server.py"]
