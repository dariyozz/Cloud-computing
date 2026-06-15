"""
Serverless LLM API - FastAPI application for TinyLlama inference.

Handles model loading, inference, and platform detection for deployment
on GCP Cloud Run and AWS Lambda using a single Docker image.
"""

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from llama_cpp import Llama
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("llm-api")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Force HuggingFace to use /tmp for cache/home (writable on Lambda)
os.environ["HF_HOME"] = "/tmp/hf"

# Exact path must match Dockerfile download
MODEL_PATH = os.getenv("MODEL_PATH", "/app/models/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf")
MODEL_REPO = "TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF"
MODEL_FILE = "tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf"
MAX_TOKENS_LIMIT = 256

# TinyLlama chat template tokens
SYS_START = "<" + "|system|" + ">"
USER_START = "<" + "|user|" + ">"
ASST_START = "<" + "|assistant|" + ">"
EOS = "<" + "/s" + ">"


def detect_platform() -> str:
    """Detect which cloud platform we are running on."""
    if os.getenv("K_SERVICE"):
        return "gcp"
    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        return "aws"
    return "local"


PLATFORM = detect_platform()

# ---------------------------------------------------------------------------
# Model singleton
# ---------------------------------------------------------------------------
model: Optional[Llama] = None


def load_model() -> Llama:
    """Load the TinyLlama GGUF model into memory.

    The model file should already exist in the container image (baked in
    during Docker build). Falls back to HuggingFace download if missing.
    On Lambda, fallback download must go to /tmp.
    """
    global model
    
    # 1. Try pre-baked model path
    if os.path.exists(MODEL_PATH):
        load_path = MODEL_PATH
        size_mb = os.path.getsize(load_path) / 1024 / 1024
        logger.info("Found baked-in model at %s (%.1f MB)", load_path, size_mb)
    else:
        # Fallback logic
        load_path = f"/tmp/models/{MODEL_FILE}"
        
        # Check if already downloaded to tmp
        if os.path.exists(load_path):
             size_mb = os.path.getsize(load_path) / 1024 / 1024
             logger.info("Found cached model in /tmp at %s (%.1f MB)", load_path, size_mb)
        else:
            logger.warning("Model NOT found at %s. Directory contents of /app/models:", os.path.dirname(MODEL_PATH))
            try:
                logger.info(os.listdir(os.path.dirname(MODEL_PATH)))
            except Exception as e:
                logger.warning("Could not list %s: %s", os.path.dirname(MODEL_PATH), e)
                
            logger.warning("Attempting fallback download to /tmp...")
            
            from huggingface_hub import hf_hub_download
            
            os.makedirs(os.path.dirname(load_path), exist_ok=True)
            load_path = hf_hub_download(
                repo_id=MODEL_REPO,
                filename=MODEL_FILE,
                local_dir=os.path.dirname(load_path),
                local_dir_use_symlinks=False,
            )
            logger.info("Downloaded model to %s", load_path)

    cpu_count = os.cpu_count() or 1
    n_threads = max(1, cpu_count - 1) if cpu_count > 2 else cpu_count

    model = Llama(
        model_path=load_path,
        n_ctx=1024,
        n_threads=n_threads,
        n_batch=512,
        verbose=False,
        use_mlock=True,
    )
    logger.info("Model loaded (threads=%d, platform=%s)", n_threads, PLATFORM)
    return model


def run_inference(prompt: str, max_tokens: int) -> tuple[str, float]:
    """Run inference and return (generated_text, inference_time_seconds).

    Formats the prompt using TinyLlama's chat template before generation.
    """
    assert model is not None

    formatted = (
        f"{SYS_START}\nYou are a helpful assistant.{EOS}\n"
        f"{USER_START}\n{prompt}{EOS}\n"
        f"{ASST_START}"
    )

    start = time.time()
    output = model(
        formatted,
        max_tokens=max_tokens,
        temperature=0.7,
        top_p=0.9,
        stop=[EOS],
        echo=False,
    )
    elapsed = time.time() - start

    text = output["choices"][0]["text"].strip()
    return text, elapsed


# ---------------------------------------------------------------------------
# Lifespan - load and warm up model on startup
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    t0 = time.time()
    load_model()
    logger.info("Model ready in %.2fs - warming up...", time.time() - t0)

    run_inference("Hello", max_tokens=1)
    logger.info("Warm-up complete")
    yield
    logger.info("Shutting down")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Serverless LLM API",
    description="TinyLlama inference on GCP Cloud Run and AWS Lambda",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class GenerateRequest(BaseModel):
    prompt: str = Field(
        ..., min_length=1, max_length=4000,
        description="Text prompt for the model",
    )
    max_tokens: int = Field(
        default=50, ge=1, le=MAX_TOKENS_LIMIT,
        description="Max tokens to generate (1-256)",
    )


class GenerateResponse(BaseModel):
    request_id: str
    response: str
    inference_time_ms: float
    total_time_ms: float
    platform: str
    prompt_length: int
    max_tokens: int


class HealthResponse(BaseModel):
    status: str
    platform: str
    model_loaded: bool


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
@app.middleware("http")
async def request_tracking(request: Request, call_next):
    """Attach request ID and platform header to every response."""
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    request.state.start_time = time.time()

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Platform"] = PLATFORM
    return response


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.post("/generate", response_model=GenerateResponse)
async def generate(body: GenerateRequest, request: Request):
    """Generate text from a prompt using TinyLlama."""
    if model is None:
        raise HTTPException(status_code=503, detail="Model not loaded yet")

    try:
        text, inference_s = run_inference(body.prompt, body.max_tokens)
    except Exception as e:
        logger.error("Inference failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Inference error: {e}")

    total_s = time.time() - request.state.start_time

    return GenerateResponse(
        request_id=request.state.request_id,
        response=text,
        inference_time_ms=round(inference_s * 1000, 2),
        total_time_ms=round(total_s * 1000, 2),
        platform=PLATFORM,
        prompt_length=len(body.prompt),
        max_tokens=body.max_tokens,
    )


@app.get("/health", response_model=HealthResponse)
async def health():
    """Health check - used by load balancers and deployment scripts."""
    return HealthResponse(
        status="ok" if model is not None else "loading",
        platform=PLATFORM,
        model_loaded=model is not None,
    )


@app.get("/")
async def root():
    """Service info."""
    return {
        "service": "serverless-llm-api",
        "version": "1.0.0",
        "platform": PLATFORM,
        "model": "TinyLlama-1.1B-Chat (Q4_K_M)",
        "endpoints": ["/generate", "/health"],
    }
