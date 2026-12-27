#!/usr/bin/env python3
"""Make her voice for a phone: ONNX models and word lists. See README.md.

  convert.py --app            for the app, into app/src/voice/voice
  convert.py OUTPUT_FOLDER    the folder that runs in Termux, with the service
"""

import json
import shutil
import struct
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


class Frames(torch.nn.Module):
    """Put in the place of the last part of the voice model, which turns frames into sound, to get the frames themselves."""

    def forward(self, frames, g=None):
        return frames


class Sound(torch.nn.Module):
    """Only that last part. It looks 12 frames ahead and back, so it can work on a sentence piece by piece."""

    def __init__(self, model):
        super().__init__()
        self.dec = model.dec
        self.speaker = model.emb_g(torch.zeros(1, dtype=torch.long)).unsqueeze(-1).detach()

    def forward(self, frames):
        return self.dec(frames, g=self.speaker)[0, 0]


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
                                noise_scale=DEFAULT_NOISE, noise_scale_w=DEFAULT_NOISEW, sdp_ratio=DEFAULT_SDP_RATIO)[0]


class Whole(English):
    def forward(self, *inputs):
        return super().forward(*inputs)[0, 0]


def make_voice(out, app=False):
    folder = Path(snapshot_download(VOICE_REPO, revision=VOICE_REVISION, allow_patterns=[f"{VOICE_DIR}/*"])) / VOICE_DIR
    tts = TTSModel(folder / VOICE_FILE, folder / "config.json", folder / "style_vectors.npy", "cpu")
    tts.load()
    vectors = np.load(folder / "style_vectors.npy")
    styles = {name: (vectors[0] + (vectors[i] - vectors[0]) * DEFAULT_STYLE_WEIGHT).astype(np.float32)
              for name, i in tts.style2id.items()}
    n = 41
    example = (torch.randint(1, 100, (1, n)), torch.randint(7, 10, (1, n)), torch.randn(1, 1024, n),
               torch.from_numpy(styles["Neutral"])[None], torch.ones(1))
    inputs = ["sounds", "tones", "meaning", "style", "length"]
    sizes = {"sounds": {1: "n"}, "tones": {1: "n"}, "meaning": {2: "n"}}
    net = tts._TTSModel__net_g.eval()
    if app:
        export(Sound(net), (torch.randn(1, 192, 60),), out / "sound.onnx", ["frames"], "audio",
               {"frames": {2: "t"}, "audio": {0: "samples"}})
        net.dec = Frames()
        export(English(net), example, out / "melody.onnx", inputs, "frames", {**sizes, "frames": {2: "t"}})
    else:
        np.savez(out / "styles.npz", **styles)
        export(Whole(net), example, out / "voice.onnx", inputs, "audio", {**sizes, "audio": {0: "samples"}})
    return styles


def export(model, example, path, inputs, output, sizes):
    with torch.no_grad():
        torch.onnx.export(model.eval(), example, path, dynamo=False, opset_version=17,
                          input_names=inputs, output_names=[output], dynamic_axes=sizes)
    halve(path)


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


def make_language(out, small=False):
    """8-bit weights in blocks. Plain dynamic quantization changed this model's output far too much.

    small stores the feed-forward half in 4 bits. That moves her melody about 40 times less than her own
    randomness does between two readings of the same sentence.
    """
    model = onnx.load(hf_hub_download(ONNX_REPO, "model.onnx", revision=ONNX_REVISION))
    options = dict(block_size=32, accuracy_level=4)
    if small:
        wide = {t.name for t in model.graph.initializer if 4096 in t.dims}
        others = [n.name for n in model.graph.node if n.op_type == "MatMul" and not wide & set(n.input)]
        quantizer = MatMulNBitsQuantizer(model, is_symmetric=False, bits=4, nodes_to_exclude=others, **options)
        quantizer.process()
        model = quantizer.model.model
    quantizer = MatMulNBitsQuantizer(model, is_symmetric=True, bits=8, **options)
    quantizer.process()
    with tempfile.TemporaryDirectory() as tmp:
        onnx.save(quantizer.model.model, f"{tmp}/language.onnx")
        quantize_dynamic(f"{tmp}/language.onnx", out / "language.onnx", weight_type=QuantType.QInt8,
                         op_types_to_quantize=["Gather"])


def make_text(out, app_styles=None):
    bert = snapshot_download(BERT_REPO, revision=BERT_REVISION, allow_patterns=["*config.json", "spm.model"])
    tokenizer = bert_models.load_tokenizer(Languages.EN, bert)
    pieces = json.loads(tokenizer.backend_tokenizer.to_str())["model"]["vocab"]

    # Imported late: g2p looks for the tokenizer.
    from nltk.corpus import cmudict
    from style_bert_vits2.nlp.english.g2p import _g2p

    words = {word: sounds[0] for word, sounds in cmudict.dict().items()}
    words |= {word: _g2p(word) for word in _g2p.homograph2features}
    sounds = [_g2p.idx2p[i] for i in range(len(_g2p.idx2p))]
    if app_styles is None:
        (out / "text.json").write_text(json.dumps({"pieces": pieces, "words": words, "sounds": sounds}))
        np.savez(out / "text.npz", **_g2p.variables)
        return

    from style_bert_vits2.nlp.english.g2p import eng_dict
    from style_bert_vits2.nlp.symbols import SYMBOLS

    # Two lists disagree on some words, and which one counts depends on how a word is written. "-" is "not in this list".
    known = {word.lower(): [s for syllable in syllables for s in syllable] for word, syllables in eng_dict.items()}
    other = {word: words.get(word, ["-"]) for word in sorted({*known, *words}) if words.get(word) != known.get(word)}

    def lines(name, rows):
        (out / name).write_text("".join(f"{row}\n" for row in rows))

    lines("pieces.txt", (f"{piece}\t{score!r}" for piece, score in pieces))
    lines("known.txt", (f"{word}\t{' '.join(found)}" for word, found in known.items()))
    lines("other.txt", (f"{word}\t{' '.join(found)}" for word, found in other.items()))
    lines("sounds.txt", sounds)
    lines("symbols.txt", SYMBOLS)
    with (out / "numbers.bin").open("wb") as f:
        arrays = {**_g2p.variables, **{f"style {name}": style for name, style in app_styles.items()}}
        f.write(struct.pack(">i", len(arrays)))
        for name, array in arrays.items():
            f.write(struct.pack(">H", len(name)) + name.encode() + struct.pack(f">i{array.ndim}i", array.ndim, *array.shape))
            f.write(array.astype(">f4").tobytes())


def main():
    if sys.argv[1] == "--app":
        out = HERE / "app/src/voice/voice"
        out.mkdir(parents=True, exist_ok=True)
        make_text(out, make_voice(out, app=True))
        make_language(out, small=True)
        print("Made", out)
        return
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
