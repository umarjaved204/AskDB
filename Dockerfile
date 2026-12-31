FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/src HF_HOME=/opt/huggingface

# The CPU build of torch: the default one for Linux adds several GB of GPU libraries.
RUN pip install --no-cache-dir torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The embedding model is part of the image, so the containers never download it.
COPY src/askdb/config.py src/askdb/
RUN python -c "from askdb.config import EMBEDDING_MODEL; from sentence_transformers import SentenceTransformer; SentenceTransformer(EMBEDDING_MODEL, device='cpu')"
ENV HF_HUB_OFFLINE=1

COPY . .
RUN useradd --create-home --uid 1000 askdb && mkdir -p logs && chown askdb logs
USER askdb

CMD ["python", "-m", "streamlit", "run", "app/streamlit_app.py", "--server.address=0.0.0.0", "--server.headless=true"]
