FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/src HF_HOME=/opt/huggingface

# The CPU build of torch: the default one for Linux adds several GB of GPU libraries.
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir "$(grep '^torch==' requirements.txt)" --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt
# The version in the base image has known vulnerabilities.
RUN pip install --no-cache-dir --upgrade pip==26.3.1

# The embedding model is part of the image, so the containers never download it.
COPY src/askdb/__init__.py src/askdb/config.py src/askdb/prompts.py src/askdb/schema_filter.py src/askdb/
COPY db/glossary.yml db/examples.jsonl db/
RUN python -c "from askdb.schema_filter import _model; _model()"
ENV HF_HUB_OFFLINE=1

COPY . .
RUN useradd --create-home --uid 1000 askdb && mkdir -p logs eval/reports/tmp && chown askdb logs eval/reports/tmp
USER askdb

CMD ["python", "-m", "streamlit", "run", "app/streamlit_app.py", "--server.address=0.0.0.0", "--server.headless=true"]
