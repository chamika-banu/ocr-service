FROM python:3.11-slim-bullseye

# System dependencies
RUN apt-get update && apt-get install -y \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Set a stable path for model cache
ENV HF_HOME=/data/models/huggingface

# Install Python dependencies.
# --index-url whl/cpu forces paddle to resolve to CPU-only wheels.
COPY requirements.txt .
RUN pip install --no-cache-dir \
    --index-url https://www.paddlepaddle.org.cn/packages/stable/cpu/ \
    --extra-index-url https://pypi.org/simple/ \
    -r requirements.txt

# Copy application code
COPY schemas.py .
COPY coordinator.py .
COPY services/ ./services/
COPY routes/ ./routes/
COPY handlers/ ./handlers/
COPY utils/ ./utils/
COPY main.py .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
