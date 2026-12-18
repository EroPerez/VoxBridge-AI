import os
from pathlib import Path
import tempfile
import unittest
from voxbridge.providers import wav_bytes
from voxbridge.voice_vault import seal,unseal,private_write,decrypted_reference

try:import cryptography
except ImportError:cryptography=None

@unittest.skipUnless(cryptography,"cryptography optional dependency unavailable")
class VaultTest(unittest.TestCase):
    def test_roundtrip_tamper_and_memfd(self):
        audio=wav_bytes(b"\x01\x00"*16000*3)
        password="a-long-random-test-password"
        ciphertext=seal(audio,password)
        self.assertNotIn(audio[:500],ciphertext)
        self.assertEqual(unseal(ciphertext,password),audio)
        with self.assertRaises(ValueError):unseal(ciphertext,"incorrect-password")
        damaged=ciphertext[:-1]+bytes([ciphertext[-1]^1])
        with self.assertRaises(ValueError):unseal(damaged,password)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"profile.vbv"
            private_write(path,ciphertext)
            with self.assertRaises(FileExistsError):private_write(path,b"other")
            if hasattr(os,"memfd_create"):
                with decrypted_reference(path,password) as reference:
                    self.assertEqual(Path(reference).read_bytes(),audio)
                self.assertFalse(Path(reference).exists())
