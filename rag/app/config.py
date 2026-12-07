"""Settings, read from environment variables (or a local .env file). No secrets in code."""
import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://handbook:handbook@localhost:5433/handbook")
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg://handbook:handbook@localhost:5433/handbook_test"
)

MODEL_MODE = os.getenv("MODEL_MODE", "fake")  # "fake" or "real"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
EMBEDDING_MODEL = "text-embedding-3-small"
LLM_MODEL = "claude-haiku-5-5"
EMBEDDING_DIMS = 1536

SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.3"))
MAX_INGEST_ATTEMPTS = int(os.getenv("MAX_INGEST_ATTEMPTS", "3"))
STORAGE_DIR = os.getenv("STORAGE_DIR", "./storage")  # where uploaded files are kept
