import json
import tempfile
import unittest
from pathlib import Path

try:
    import torch  # noqa: F401
    import transformers
    import onnx  # noqa: F401
    import onnxruntime  # noqa: F401
except ImportError:
    transformers = None

from scripts import create_phoneme_model as creator
from voxbridge.manifest import verify_manifest

VOCAB = {"<pad>": 0, "<s>": 1, "</s>": 2, "<unk>": 3, "θ": 4, "s": 5}


def tiny_checkpoint(folder, vocab=VOCAB):
    from transformers import Wav2Vec2Config, Wav2Vec2ForCTC
    cfg = Wav2Vec2Config(vocab_size=len(vocab), hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
                         intermediate_size=64, conv_dim=(16,) * 7, feat_extract_norm="layer",
                         conv_kernel=(10, 3, 3, 3, 3, 2, 2), conv_stride=(5, 2, 2, 2, 2, 2, 2),
                         num_conv_pos_embeddings=16, num_conv_pos_embedding_groups=2, pad_token_id=0)
    Wav2Vec2ForCTC(cfg).save_pretrained(folder)
    (folder / "vocab.json").write_text(json.dumps(vocab))
    (folder / "README.md").write_text("---\nlicense: apache-2.0\n---\n")


class CreatePhonemeModelTest(unittest.TestCase):
    def test_rejects_vocab_without_pad(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "vocab.json").write_text(json.dumps({"a": 0, "b": 1}))
            with self.assertRaises(ValueError):
                creator.check_vocab(Path(tmp))

    def test_rejects_non_contiguous_vocab(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "vocab.json").write_text(json.dumps({"<pad>": 0, "a": 5}))
            with self.assertRaises(ValueError):
                creator.check_vocab(Path(tmp))

    @unittest.skipIf(transformers is None, "torch/transformers/onnx not installed")
    def test_creates_verified_model_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "src", Path(tmp) / "out" / "phoneme"
            source.mkdir()
            tiny_checkpoint(source)
            creator.create(dest, str(source))
            manifest = verify_manifest(dest)
            self.assertIn("phonemes.onnx", manifest["files"])
            self.assertIn("vocab.json", manifest["files"])
            with self.assertRaises(RuntimeError):
                creator.create(dest, str(source))
            self.assertEqual([p.name for p in dest.parent.iterdir()], ["phoneme"])

    @unittest.skipIf(transformers is None, "torch/transformers/onnx not installed")
    def test_vocab_size_mismatch_fails_without_leaving_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "src", Path(tmp) / "out" / "phoneme"
            source.mkdir()
            tiny_checkpoint(source)
            (source / "vocab.json").write_text(json.dumps({**VOCAB, "k": 6}))
            with self.assertRaises(ValueError):
                creator.create(dest, str(source))
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
