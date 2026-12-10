from pathlib import Path
import os
from dotenv import load_dotenv
import logging
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
DATABASE_URL = os.getenv("DATABASE_URL")
AWS_REGION = os.getenv('AWS_REGION')
SQS_QUEUE_URL = os.getenv('SQS_QUEUE_URL')
AWS_PROFILE = os.getenv('AWS_PROFILE')

CLAP_CHECKPOINT = os.getenv("CLAP_CHECKPOINT", str(BASE_DIR / "music_audioset_epoch_15_esc_90.14.pt"))
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not set")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

def setup_logging():
    logging.basicConfig(
        level=LOG_LEVEL.upper(),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)