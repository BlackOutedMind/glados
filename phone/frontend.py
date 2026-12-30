"""From a sentence to the numbers her voice model reads, without PyTorch.

The rules come from the style-bert-vits2 package, so she reads text as voice/ does.
Two things that package needs don't install on a phone, and are replaced here:
the tokenizer (transformers) and the pronunciation of unknown words (g2p_en).
convert.py makes their data, and tests/test_phone.py explains how to compare.
"""

import json
import re
import sys
import types
from pathlib import Path

import numpy as np

UNKNOWN = ["<pad>", "<unk>", "</s>", *"abcdefghijklmnopqrstuvwxyz"]
START, END = 2, 3       # in the list of sounds
MAX_SOUNDS = 20
WORD = re.compile(r"[a-z](?:[a-z'\-]*[a-z])?|\.\.\.|[^\sa-z]")


class Tokenizer:
    """DeBERTa v3's tokenizer (SentencePiece unigram) for the plain ASCII that speech_text.clean leaves."""

    def __init__(self, pieces):
        self.score = {piece: score for piece, score in pieces}
        self.id = {piece: i for i, (piece, _) in enumerate(pieces)}
        self.longest = max(map(len, self.score))

    def tokenize(self, text):
        # Spaces at the end go, one at the start counts, and each word begins with the mark.
        text = re.sub(" {2,}", " ", text.rstrip()).replace(" ", "▁")
        if not text:
            return []
        if text[0] != "▁":
            text = "▁" + text
        return [piece for word in re.findall("▁[^▁]*", text) for piece in self.split(word)]

    def split(self, word):
        """The most likely way to cut a word into known pieces."""
        best = [(0.0, 0)] + [(-np.inf, 0)] * len(word)
        for end in range(1, len(word) + 1):
            for start in range(max(0, end - self.longest), end):
                score = self.score.get(word[start:end])
                if score is not None and best[start][0] + score > best[end][0]:
                    best[end] = (best[start][0] + score, start)
        pieces, end = [], len(word)
        while end:
            start = best[end][1]
            pieces.append(word[start:end])
            end = start
        return pieces[::-1]


class Pronounce:
    """g2p_en for one word: a list of known words, else its small neural network."""

    def __init__(self, words, sounds, weights):
        self.words, self.sounds, self.w = words, sounds, weights

    def __call__(self, text):
        found = []
        for word in WORD.findall(re.sub(r"[^ a-z'.,?!\-]", "", text.lower())):
            found += self.words.get(word) or (self.guess(word) if re.search("[a-z]", word) else [word])
        return found

    def step(self, side, x, h):
        a = self.w[f"{side}_w_ih"] @ x + self.w[f"{side}_b_ih"]
        b = self.w[f"{side}_w_hh"] @ h + self.w[f"{side}_b_hh"]
        size = len(h)
        reset, update = np.split(1 / (1 + np.exp(-(a[:2 * size] + b[:2 * size]))), 2)
        return (1 - update) * np.tanh(a[2 * size:] + reset * b[2 * size:]) + update * h

    def guess(self, word):
        h = np.zeros(self.w["enc_w_hh"].shape[1], np.float32)
        for letter in [*word, "</s>"]:
            h = self.step("enc", self.w["enc_emb"][UNKNOWN.index(letter) if letter in UNKNOWN else 1], h)
        sound, found = START, []
        for _ in range(MAX_SOUNDS):
            h = self.step("dec", self.w["dec_emb"][sound], h)
            sound = int((self.w["fc_w"] @ h + self.w["fc_b"]).argmax())
            if sound == END:
                break
            found.append(self.sounds[sound])
        return found


class Frontend:
    def __init__(self, folder):
        data = json.loads((Path(folder) / "text.json").read_text())
        with np.load(Path(folder) / "text.npz") as weights:
            pronounce = Pronounce(data["words"], data["sounds"], dict(weights))
        self.tokenizer = Tokenizer(data["pieces"])

        # Stand-ins, put in place before the package looks for the real ones.
        bert_models = types.ModuleType("style_bert_vits2.nlp.bert_models")
        bert_models.load_tokenizer = lambda *_: self.tokenizer
        g2p_en = types.ModuleType("g2p_en")
        g2p_en.G2p = lambda: pronounce
        import style_bert_vits2.nlp as nlp
        sys.modules["g2p_en"], sys.modules[bert_models.__name__] = g2p_en, bert_models
        nlp.bert_models = bert_models
        self.nlp = nlp

    def __call__(self, text):
        """Inputs for language.onnx and voice.onnx, and which token each sound belongs to."""
        text, sounds, tones, per_token = self.nlp.clean_text(text, self.nlp.Languages.EN)
        sounds, tones, _ = self.nlp.cleaned_text_to_sequence(sounds, tones, self.nlp.Languages.EN)
        tokens = [self.tokenizer.id[p] for p in self.tokenizer.tokenize(text)]
        ids = [self.tokenizer.id["[CLS]"], *tokens, self.tokenizer.id["[SEP]"]]
        # The model wants a blank before, between and after the sounds.
        counts = [2 * n for n in per_token]
        counts[0] += 1
        return {"ids": np.array([ids], np.int64), "sounds": blanks(sounds), "tones": blanks(tones),
                "token": np.repeat(np.arange(len(ids)), counts)}


def blanks(values):
    out = np.zeros((1, 2 * len(values) + 1), np.int64)
    out[0, 1::2] = values
    return out
