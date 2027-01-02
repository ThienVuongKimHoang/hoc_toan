"""Dựng model chấm phát âm cho pron_engine.py (chạy 1 lần trên máy có torch, KHÔNG chạy trên server).

  pip install torch transformers onnx onnxruntime==1.19.2
  USE_TF=0 python scripts/build_pron_model.py --out models
  scp models/phoneme.onnx models/phoneme.onnx.data models/vocab.json root@<server>:/root/hoc_toan/models/

Các bước: tải facebook/wav2vec2-lv-60-espeak-cv-ft → xuất ONNX → lượng tử int8 (chỉ MatMul: onnxruntime CPU
không có ConvInteger) → lưu trọng số ra file external data để onnxruntime mmap (RAM ~50 MB khi nạp thay vì
~600 MB; server app chỉ có 2 GB). Kết quả ~340 MB.
"""
import argparse
import json
import os
import tempfile

import onnx
import torch
from huggingface_hub import hf_hub_download
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import Wav2Vec2ForCTC

MODEL = "facebook/wav2vec2-lv-60-espeak-cv-ft"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="models")
    out = ap.parse_args().out
    os.makedirs(out, exist_ok=True)
    model = Wav2Vec2ForCTC.from_pretrained(MODEL).eval()
    vocab = json.load(open(hf_hub_download(MODEL, "vocab.json")))
    json.dump(vocab, open(f"{out}/vocab.json", "w"), ensure_ascii=False)
    with tempfile.TemporaryDirectory() as tmp:
        fp32, int8 = f"{tmp}/fp32.onnx", f"{tmp}/int8.onnx"
        torch.onnx.export(model, (torch.randn(1, 48000),), fp32, input_names=["input_values"], output_names=["logits"],
                          dynamic_axes={"input_values": {1: "n"}, "logits": {1: "t"}}, opset_version=14,
                          do_constant_folding=True, dynamo=False)
        quantize_dynamic(fp32, int8, weight_type=QuantType.QInt8, op_types_to_quantize=["MatMul"])
        onnx.save_model(onnx.load(int8), f"{out}/phoneme.onnx", save_as_external_data=True,
                        all_tensors_to_one_file=True, location="phoneme.onnx.data", size_threshold=4096)
    print({f: os.path.getsize(f"{out}/{f}") >> 20 for f in os.listdir(out)}, "MB")


if __name__ == "__main__":
    main()
