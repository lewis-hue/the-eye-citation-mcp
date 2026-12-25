FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE CITATION.cff ./
COPY src ./src

RUN pip install --no-cache-dir .

ENTRYPOINT ["the-eye-citation-mcp"]
