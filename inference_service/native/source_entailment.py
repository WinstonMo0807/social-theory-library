"""Local, batched entailment diagnostics. A model score is never a publication decision."""

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


class SourceEntailment:
    def __init__(self, directory: Path, *, threads=2):
        config = json.loads((directory / "config.json").read_text())
        self.labels = {int(i): v for i, v in config["id2label"].items()}
        if set(self.labels.values()) != {"entailment", "neutral", "contradiction"}:
            raise ValueError("这个模型的输出不含原文支持、无从判断和矛盾三种关系。")
        self.maximum = int(config["max_position_embeddings"])
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.pad_id = int(config["pad_token_id"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "model_quantized.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )
        self.inputs = {node.name for node in self.session.get_inputs()}

    def score(self, pairs, *, batch_size=8):
        """None means the pair exceeded the model limit. Never silently truncate a premise."""
        encoded = self.tokenizer.encode_batch(pairs)
        ordered = sorted(
            (i for i, e in enumerate(encoded) if len(e.ids) <= self.maximum),
            key=lambda i: len(encoded[i].ids),
        )
        result = [None] * len(pairs)
        for start in range(0, len(ordered), batch_size):
            ids = ordered[start : start + batch_size]
            batch = [encoded[i] for i in ids]
            width = max(len(e.ids) for e in batch)
            input_ids = np.full((len(batch), width), self.pad_id, dtype=np.int64)
            mask = np.zeros_like(input_ids)
            types = np.zeros_like(input_ids)
            for n, example in enumerate(batch):
                size = len(example.ids)
                input_ids[n, :size] = example.ids
                mask[n, :size] = 1
                types[n, :size] = example.type_ids
            tensors = {
                "input_ids": input_ids,
                "attention_mask": mask,
                "token_type_ids": types,
            }
            logits = self.session.run(
                None, {name: tensors[name] for name in self.inputs}
            )[0]
            values = np.exp(logits - logits.max(axis=1, keepdims=True))
            for i, scores in zip(ids, values / values.sum(axis=1, keepdims=True)):
                result[i] = {self.labels[n]: float(v) for n, v in enumerate(scores)}
        return result
