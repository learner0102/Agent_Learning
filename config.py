# config.py
import os
import logging
from dotenv import load_dotenv
from datetime import datetime

# 加载环境变量
load_dotenv()

# ============ 模型配置 ============
## Qwen
# API_KEY = os.getenv("Qwen_API_KEY")
# BASE_URL = os.getenv("DB_URL")
# MODEL_NAME = os.getenv("MODEL_NAME", "qwen3.8-max")

## Ollama
API_KEY = os.getenv("Ollama_API_KEY")
BASE_URL = os.getenv("Ollama_DB_URL")
MODEL_NAME = os.getenv("Ollama_MODEL_NAME", "qwen3.8-max")


# ============ RAG配置 ============
CHUNK_SIZE = 500
CHUNK_OVERLAP = 50
TOP_K_RETRIEVAL = 5

# ============ Agent配置 ============
MAX_AGENT_STEPS = 5  # 最大循环步数，防止死循环
TEMPERATURE = 0.7

# ============ 安全过滤配置（输入审核，本地 0.5B 学生模型）============
SAFETY_ENABLED = os.getenv("SAFETY_ENABLED", "true").lower() in ("1", "true", "yes", "on")
SAFETY_MODEL_DIR = os.getenv("SAFETY_MODEL_DIR", "student/student_model_qwen25_05b")
SAFETY_DEVICE = os.getenv("SAFETY_DEVICE", "cuda")

# ============ 查询改写配置（后台 LLM 两阶段：清晰度判定 → 模糊才多表达扩展）============
# 与本地 0.5B 安全模型无关；复用 MODEL_NAME，不单独配改写模型；关闭后检索直接用原查询
REWRITE_ENABLED = os.getenv("REWRITE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
REWRITE_TIMEOUT = float(os.getenv("REWRITE_TIMEOUT", "5"))
REWRITE_MAX_VARIANTS = int(os.getenv("REWRITE_MAX_VARIANTS", "3"))

# ============ 日志配置 ============
LOG_FILE = rf"study_line\eni\logs\agent_rag_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

if not logging.root.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(LOG_FILE, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )

logger = logging.getLogger(__name__)
