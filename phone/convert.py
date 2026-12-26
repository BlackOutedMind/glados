#!/usr/bin/env python3
"""Make the folder that runs on the phone: her voice as ONNX, word lists and the service. See README.md.

  convert.py OUTPUT_FOLDER
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import onnx
import torch
from huggingface_hub import hf_hub_download, snapshot_download
from onnx import helper, numpy_helper
from onnxruntime.quantization import QuantType, quantize_dynamic
from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer
from style_bert_vits2.constants import (DEFAULT_NOISE, DEFAULT_NOISEW, DEFAULT_SDP_RATIO, DEFAULT_STYLE_WEIGHT,
                                        Languages)
from style_bert_vits2.nlp import bert_models
from style_bert_vits2.tts_model import TTSModel

# The same voice as in voice/server.py.
VOICE_REPO, VOICE_REVISION = "WarriorMama777/GLaDOS_TTS", "09e708be473183ce10e4de1447f069e115fe87a0"
VOICE_DIR = "Models/Style-Bert_VITS2/Portal_GLaDOS_v1"
VOICE_FILE = "Portal_GLaDOS_v1_e782_s50000.safetensors"
BERT_REPO, BERT_REVISION = "microsoft/deberta-v3-large", "64a8c8eab3e352a784c658aef62be1662607476f"
# The language model above, already as ONNX.
ONNX_REPO, ONNX_REVISION = "tsukumijima/deberta-v3-large-onnx", "6ae8206c31b4305707346f5ca8d036b558dafe87"

HERE = Path(__file__).resolve().parent


class English(torch.nn.Module):
    """The voice model with everything that never changes for her filled in."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, sounds, tones, meaning, style, length):
        none = torch.zeros_like(meaning)
        count = torch._shape_as_tensor(sounds)[1:2]
        language = (torch.cumsum(torch.ones_like(sounds), 1) - 1) % 2 * 2  # English, with a blank around each sound
        speaker = torch.zeros(1, dtype=torch.long)
        return self.model.infer(sounds, count, speaker, tones, language, none, none, meaning, style, length_scale=length,
                                noise_scale=DEFAULT_NOISE, noise_scale_w=DEFAULT_NOISEW, sdp_ratio=DEFAULT_SDP_RATIO)[0][0, 0]


def make_voice(out):
    folder = Path(snapshot_download(VOICE_REPO, revision=VOICE_REVISION, allow_patterns=[f"{VOICE_DIR}/*"])) / VOICE_DIR
    tts = TTSModel(folder / VOICE_FILE, folder / "config.json", folder / "style_vectors.npy", "cpu")
    tts.load()
    vectors = np.load(folder / "style_vectors.npy")
    styles = {name: (vectors[0] + (vectors[i] - vectors[0]) * DEFAULT_STYLE_WEIGHT).astype(np.float32)
              for name, i in tts.style2id.items()}
    np.savez(out / "styles.npz", **styles)
    n = 41
    example = (torch.randint(1, 100, (1, n)), torch.randint(7, 10, (1, n)), torch.randn(1, 1024, n),
               torch.from_numpy(styles["Neutral"])[None], torch.ones(1))
    with torch.no_grad():
        torch.onnx.export(English(tts._TTSModel__net_g).eval(), example, out / "voice.onnx", dynamo=False, opset_version=17,
                          input_names=["sounds", "tones", "meaning", "style", "length"], output_names=["audio"],
                          dynamic_axes={"sounds": {1: "n"}, "tones": {1: "n"}, "meaning": {2: "n"}, "audio": {0: "samples"}})
    halve(out / "voice.onnx")


def halve(path):
    """Store the weights in half precision. They are turned back while loading, so only the file gets smaller."""
    model = onnx.load(path)
    graph, casts = model.graph, []
    for tensor in list(graph.initializer):
        if tensor.data_type == onnx.TensorProto.FLOAT and np.prod(tensor.dims) > 1024:
            half = numpy_helper.from_array(numpy_helper.to_array(tensor).astype(np.float16), tensor.name + "_half")
            graph.initializer.remove(tensor)
            graph.initializer.append(half)
            casts.append(helper.make_node("Cast", [half.name], [tensor.name], to=onnx.TensorProto.FLOAT))
    nodes = [*casts, *graph.node]
    del graph.node[:]
    graph.node.extend(nodes)
    onnx.save(model, path)


def make_language(out):
    """8-bit weights in blocks. Plain dynamic quantization changed this model's output far too much."""
    model = onnx.load(hf_hub_download(ONNX_REPO, "model.onnx", revision=ONNX_REVISION))
    quantizer = MatMulNBitsQuantizer(model, block_size=32, is_symmetric=True, accuracy_level=4, bits=8)
    quantizer.process()
    with tempfile.TemporaryDirectory() as tmp:
        onnx.save(quantizer.model.model, f"{tmp}/language.onnx")
        quantize_dynamic(f"{tmp}/language.onnx", out / "language.onnx", weight_type=QuantType.QInt8,
                         op_types_to_quantize=["Gather"])


def make_text(out):
    bert = snapshot_download(BERT_REPO, revision=BERT_REVISION, allow_patterns=["*config.json", "spm.model"])
    tokenizer = bert_models.load_tokenizer(Languages.EN, bert)
    pieces = json.loads(tokenizer.backend_tokenizer.to_str())["model"]["vocab"]

    # Imported late: g2p looks for the tokenizer.
    from nltk.corpus import cmudict
    from style_bert_vits2.nlp.english.g2p import _g2p

    words = {word: sounds[0] for word, sounds in cmudict.dict().items()}
    words |= {word: _g2p(word) for word in _g2p.homograph2features}
    sounds = [_g2p.idx2p[i] for i in range(len(_g2p.idx2p))]
    (out / "text.json").write_text(json.dumps({"pieces": pieces, "words": words, "sounds": sounds}))
    np.savez(out / "text.npz", **_g2p.variables)


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    make_text(out)
    make_voice(out)
    make_language(out)
    for file in [HERE / "server.py", HERE / "frontend.py", HERE / "install.sh", HERE / "start.sh", HERE / "open-ava.sh",
                 HERE.parent / "voice" / "speech_text.py"]:
        shutil.copy(file, out)
    print("Made", out)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main()
