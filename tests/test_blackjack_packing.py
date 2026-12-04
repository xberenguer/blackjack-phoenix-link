import hashlib
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zlib

import zopfli
from zopfli import zlib as zopfli_zlib


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_components", ROOT / "tools/build-components.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class BlackjackPackingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.raw = {
            "sprites": bytes(range(256)) * 8 + b"sprite\x00\xff\x13\x88" * 2048,
            "fonts": b"glyph-metrics\x00\x01\x7f\x80\xff" * 1024,
            "audio": b"".join(struct.pack("<h", (i % 127 - 63) * 512) for i in range(4096)),
        }
        for name, contents in self.raw.items():
            (self.assets / f"{name}.bin").write_bytes(contents)

    def packed(self):
        return {name: (self.assets / f"{name}.zlib").read_bytes() for name in self.raw}

    def test_pinned_encoder_streams_decode_to_exact_unmodified_assets_and_registry_lengths(self):
        self.assertEqual(zopfli.__version__, "0.4.3")
        with mock.patch.object(zopfli_zlib, "compress", wraps=zopfli_zlib.compress) as encoder:
            proof = builder.pack_blackjack_banks(self.root)
        self.assertEqual(encoder.call_count, 3)
        for call in encoder.call_args_list:
            self.assertEqual(call.kwargs, {"numiterations": 15, "blocksplitting": True,
                                           "blocksplittingmax": 15})
        registry = (self.assets / "packed-banks.inc.rs").read_text()
        self.assertEqual(registry.count("include_bytes!"), 3)
        for name, packed in self.packed().items():
            raw = self.raw[name]
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(packed, len(raw) + 1) + decoder.flush()
            self.assertEqual(decoded, raw)
            self.assertTrue(decoder.eof)
            self.assertEqual(decoder.unused_data, b"")
            self.assertEqual(decoder.unconsumed_tail, b"")
            self.assertEqual((self.assets / f"{name}.bin").read_bytes(), raw)
            self.assertIn(f'(include_bytes!("../assets/{name}.zlib"), {len(raw)})', registry)
            bank = proof[name]
            self.assertEqual(bank["original_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(bank["packed_sha256"], hashlib.sha256(packed).hexdigest())
            self.assertEqual(bank["original_bytes"], len(raw))
            self.assertEqual(bank["packed_bytes"], len(packed))
            self.assertLessEqual(len(packed), len(zlib.compress(raw, 9)))
            options = bank["compression"]["candidates"]["zopfli"]
            self.assertEqual(options["version"], "0.4.3")
            self.assertEqual(options["numiterations"], 15)
        self.assertTrue(any(bank["compression"]["selected"] == "zopfli" for bank in proof.values()))

    def test_repeated_real_encoding_is_byte_identical_including_proof_and_registry(self):
        first = builder.pack_blackjack_banks(self.root)
        streams = self.packed()
        registry = (self.assets / "packed-banks.inc.rs").read_bytes()
        second = builder.pack_blackjack_banks(self.root)
        self.assertEqual(self.packed(), streams)
        self.assertEqual(second, first)
        self.assertEqual((self.assets / "packed-banks.inc.rs").read_bytes(), registry)

    def test_smaller_zlib_fallback_and_equal_size_tie_keep_the_existing_stream(self):
        for level in (0, 9):
            with self.subTest(candidate_level=level):
                with mock.patch.object(zopfli_zlib, "compress",
                                       side_effect=lambda raw, **_options: zlib.compress(raw, level)):
                    proof = builder.pack_blackjack_banks(self.root)
                for name, packed in self.packed().items():
                    self.assertEqual(packed, zlib.compress(self.raw[name], 9))
                    self.assertEqual(proof[name]["compression"]["selected"], "zlib")

    def test_unreviewed_encoder_version_is_rejected_before_writing_banks(self):
        with mock.patch.object(zopfli, "__version__", "0.4.4"):
            with self.assertRaisesRegex(ValueError, "requires zopfli==0.4.3"):
                builder.pack_blackjack_banks(self.root)
        self.assertFalse(list(self.assets.glob("*.zlib")))
        self.assertFalse((self.assets / "packed-banks.inc.rs").exists())

    def test_wrong_decoded_bytes_cannot_be_written_as_a_verified_bank(self):
        with mock.patch.object(zopfli_zlib, "compress", return_value=zlib.compress(b"", 9)):
            with self.assertRaisesRegex(ValueError, "Lossless Blackjack bank packing failed"):
                builder.pack_blackjack_banks(self.root)
        self.assertFalse(list(self.assets.glob("*.zlib")))
        for name, raw in self.raw.items():
            self.assertEqual((self.assets / f"{name}.bin").read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
