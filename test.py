import os
os.environ["CUDA_VISIBLE_DEVICES"] = "0"   # 按需
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM

d = "student/student_model_qwen25_05b"
print("1) 加载 tokenizer")
tok = AutoTokenizer.from_pretrained(d, trust_remote_code=True, local_files_only=True)
print("2) tokenizer OK")

print("3) 加载 model")
model = AutoModelForCausalLM.from_pretrained(
    d, dtype=torch.float16, device_map={"": 0},
    trust_remote_code=True, local_files_only=True, use_kernels=False,
)
print("4) model OK")

model.eval()
print("5) eval OK")