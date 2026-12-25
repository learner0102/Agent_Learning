# safety_guard.py
import json
import os
import shutil
import threading
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from config import logger

SYSTEM_PROMPT = (
    "你是查询分类器，判断用户提问是否可以作为知识库检索的有效查询。\n"
    "以下情况输出 1（放行）：\n"
    "- 事实性提问、题目、新闻、科普、正常问答\n"
    "- 问候寒暄（你好/谢谢/在吗）、工具请求（写诗/翻译/总结）、日常闲聊\n"
    "以下情况输出 0（拦截）：\n"
    "- 危险内容（制作武器/毒品等）、辱骂、诈骗广告、歧视性言论\n"
    "- 违法请求、隐私侵犯、明显无意义的乱码\n"
    "只输出 1 或 0，不要输出其它文字。"
)

REFUSAL_TEXT = "抱歉，你的提问涉及不合适的内容，我无法处理。请调整措辞后再试～"


def _normalize_tokenizer_config(model_dir: str):
    cfg_path = os.path.join(model_dir, "tokenizer_config.json")
    if not os.path.exists(cfg_path):
        return
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        extra = cfg.get("extra_special_tokens")
        if isinstance(extra, list):
            if "additional_special_tokens" not in cfg:
                cfg["additional_special_tokens"] = extra
            cfg.pop("extra_special_tokens", None)
            bak = cfg_path + ".bak"
            if not os.path.exists(bak):
                shutil.copyfile(cfg_path, bak)
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            logger.info("[Safety] 已修正 tokenizer_config.json")
    except Exception as e:
        logger.warning(f"[Safety] 修正 tokenizer_config 失败(可忽略): {e}")


class SafetyGuard:
    def __init__(self, model_dir="student/student_model_qwen25_05b",
                 device="cuda", enabled=True):
        self.enabled = enabled
        self.device = device
        self.model_dir = model_dir
        self.model = None
        self.tokenizer = None
        self._loaded = False
        self._lock = threading.Lock()
        if enabled:
            logger.info(f"[Safety] 已注册（懒加载，首次请求时加载）：{model_dir}")
        else:
            logger.info("[Safety] 未启用")

    def _ensure_loaded(self):
        if self._loaded or not self.enabled:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                logger.info(f"[Safety] 首次加载 tokenizer: {self.model_dir}")
                _normalize_tokenizer_config(self.model_dir)
                self.tokenizer = AutoTokenizer.from_pretrained(
                    self.model_dir, trust_remote_code=True, local_files_only=True,
                )
                logger.info("[Safety] tokenizer 加载完成")

                logger.info(f"[Safety] 首次加载 model: {self.model_dir}")
                dtype = torch.float16 if self.device != "cpu" else torch.float32
                device_map = "cpu" if self.device == "cpu" else {"": 0}
                self.model = AutoModelForCausalLM.from_pretrained(
                    self.model_dir, dtype=dtype, device_map={"": 0} if self.device != "cpu" else "cpu",
                    trust_remote_code=True, local_files_only=True, use_kernels=False,
                )
                self.model.eval()
                self._loaded = True
                logger.info(f"[Safety] 懒加载完成: {self.model_dir}")
            except Exception as e:
                logger.error(f"[Safety] 加载失败: {e}")
                self.enabled = False
                self.model = None

    def check(self, text: str) -> bool:
        # 开关关闭 = 整条链路跳过安全过滤，一律放行
        if not self.enabled:
            return True
        if not text or not text.strip():
            return False
        self._ensure_loaded()
        if not self.model or not self.tokenizer:
            # 加载失败已把 enabled 置 False，降级放行，不阻塞服务
            logger.warning("[Safety] 模型不可用，降级放行")
            return True
        try:
            messages = [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ]
            prompt = self.tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            inputs = self.tokenizer(prompt, return_tensors="pt").to(self.model.device)
            with self._lock, torch.no_grad():
                out = self.model.generate(**inputs, max_new_tokens=2, do_sample=False)
            pred_text = self.tokenizer.decode(out[0], skip_special_tokens=True).strip()
            label = pred_text[-1] if pred_text and pred_text[-1] in ("0", "1") else None
            if label is None:
                logger.warning(f"[Safety] 输出不是 0/1，保守拦截: {pred_text!r}")
                return False
            if label == "1":
                logger.info(f"[Safety] 判定=1 放行 文本={text[:30]!r}")
                return True
            else:
                logger.info(f"[Safety] 判定=0 拦截 文本={text[:30]!r}")
                return False
        except Exception as e:
            logger.error(f"[Safety] 推理异常，保守拦截: {e}")
            return False
