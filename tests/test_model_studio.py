import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voxbridge.model_studio import preferences, inventory, hex_catalog, practice_voices, voice_requirements
from voxbridge.providers import decoding_beams, NEUTTS_FILES
from voxbridge.studio import CONFIGS, ROOT


class ModelStudioTest(unittest.TestCase):
    def test_practice_profiles_are_local_and_language_aware(self):
        linux = {v["id"]: v for v in practice_voices(ROOT, CONFIGS, "linux")}
        self.assertNotIn("glossary.example", linux)
        self.assertNotIn("cloud.example", linux)
        self.assertEqual(linux["flite-en"]["languages"], ["en"])
        self.assertEqual(linux["installed.example"]["languages"], ["en", "es"])
        self.assertNotIn("flite-en", [v["id"] for v in practice_voices(ROOT, CONFIGS, "win32")])

    def test_voice_requirements_check_config_reference_and_consent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            piper = dict(provider="piper", voices={"en": "voice.onnx"})
            (root / "voice.onnx").touch()
            self.assertEqual(voice_requirements(piper, root), ["Piper"])
            (root / "voice.onnx.json").touch()
            self.assertEqual(voice_requirements(piper, root), [])
            voice = dict(provider="neutts", model=".", reference_transcript="hola", reference_vault="vault")
            self.assertEqual(voice_requirements(voice, root),
                             ["autorización", "NeuTTS", "muestra de voz"])
            for name in NEUTTS_FILES:
                (root / name).write_bytes(b"weights")
            (root / "vault").touch()
            self.assertEqual(voice_requirements(voice, root), ["autorización"])
            voice["consent"] = "own_or_authorized_voice"
            self.assertEqual(voice_requirements(voice, root), [])

    def test_settings_are_scoped_and_consent_cannot_be_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = dict(theme="system", call="installed.example", listen="hex.example",
                            filePreset="quality", listenPreset="fast")
            preferences(root, CONFIGS, settings)
            for request in [{"cloud": True}, {"call": "../config"}, {"record": "true"},
                            {"filePreset": "unsafe"}, {"theme": "other"}]:
                with self.assertRaises(ValueError):
                    preferences(root, CONFIGS, request)
            self.assertEqual(preferences(root, CONFIGS), settings)

    def test_catalog(self):
        models = {item["id"]: item for item in inventory(ROOT, CONFIGS)}
        self.assertNotIn("flite-en", models)
        self.assertTrue(models["hex.example"]["hex"])
        self.assertTrue(models["cloud.example"]["hybrid"])
        self.assertEqual(models["installed.example"]["voice"], "piper")

    def test_hex_only_reports_display_fields(self):
        with patch("voxbridge.hex_api.Hex") as client:
            client.return_value.request.return_value = {"models": [
                {"name": "Parakeet", "installed": True, "token": "private"}]}
            self.assertEqual(hex_catalog(), [{"name": "Parakeet", "installed": True}])

    def test_hex_catalog_accepts_bare_model_list(self):
        with patch("voxbridge.hex_api.Hex") as client:
            client.return_value.request.return_value = [
                {"id": "parakeet_v2", "name": "Parakeet v2", "installed": False}]
            self.assertEqual(hex_catalog(), [{"name": "Parakeet v2", "installed": False}])

    def test_hex_catalog_missing_discovery_is_actionable(self):
        with patch("voxbridge.hex_api.Hex", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(ValueError, "Abre Hex"):
                hex_catalog()

    def test_local_beam_sizes(self):
        for preset, expected in [("fast", (1, 1)), ("balanced", (1, 2)), ("quality", (4, 4))]:
            with patch.dict(os.environ, VOXBRIDGE_PRESET=preset):
                self.assertEqual(decoding_beams(), expected)

    def test_combine_cloud_translation_with_local_asr(self):
        from voxbridge.model_studio import compose
        from voxbridge.studio import build_command
        data = dict(config="installed.example", translation="cloud.example", voice="hex.example")
        cfg = compose(ROOT, CONFIGS, data)
        self.assertEqual(cfg["profile"], "hybrid")
        self.assertNotIn("asr", cfg["cloud"])
        self.assertTrue(cfg["cloud"]["translation"])
        self.assertEqual(cfg["tts"]["provider"], "piper")
        with self.assertRaisesRegex(ValueError, "cloud permission"):
            build_command("start", data)
        with self.assertRaises(ValueError):
            compose(ROOT, CONFIGS, dict(data, voice="../private"))

    def test_hex_preflight_reports_spanish_errors_before_spawning(self):
        from unittest.mock import patch
        from voxbridge.model_studio import hex_preflight
        from voxbridge.providers import ProviderError
        hex_preflight({"asr": {"provider": "whisper"}})  # non-Hex profiles are untouched
        cfg = {"asr": {"provider": "hex", "language": "auto"}}
        with patch("voxbridge.hex_api.Hex", side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(ValueError, "Abre Hex"):
                hex_preflight(cfg)
        with patch("voxbridge.hex_api.Hex", side_effect=ProviderError("Hex live engine unavailable")):
            with self.assertRaisesRegex(ValueError, "Hex no está listo: Hex live engine unavailable"):
                hex_preflight(cfg)
        with patch("voxbridge.hex_api.Hex"):
            hex_preflight(cfg)

    def test_start_with_hex_runs_preflight(self):
        from unittest.mock import patch
        from voxbridge.studio import build_command
        data = dict(config="hex.example", mine="es", theirs="en", mic="m", headphones="h",
                    outMode="translate", inMode="captions", original=True, consent=True)
        with patch("voxbridge.studio.hex_preflight", side_effect=ValueError("Hex no está listo")) as pre:
            with self.assertRaisesRegex(ValueError, "Hex no está listo"):
                build_command("start", data)
        self.assertEqual(pre.call_args.args[0]["asr"]["provider"], "hex")

    def test_vad_silence_passthrough_and_validation(self):
        from voxbridge.studio import build_command
        base = dict(config="installed.example", mine="es", theirs="en", mic="m",
                    headphones="h", outMode="translate", inMode="translate", consent=True)
        command = build_command("start", dict(base, vadSilenceMs=250))
        self.assertIn("--vad-silence-ms", command)
        self.assertIn("250", command)
        for bad in (50, 1500, "x"):
            with self.assertRaisesRegex(ValueError, "100–1000"):
                build_command("start", dict(base, vadSilenceMs=bad))

    def test_max_segment_passthrough_and_validation(self):
        from voxbridge.studio import build_command
        base = dict(config="installed.example", mine="es", theirs="en", mic="m",
                    headphones="h", outMode="translate", inMode="translate", consent=True)
        command = build_command("start", dict(base, maxSegmentMs=3000))
        self.assertIn("--max-segment-ms", command)
        self.assertIn("3000", command)
        self.assertNotIn("--max-segment-ms", build_command("start", base))
        for bad in (100, 9000, "x"):
            with self.assertRaisesRegex(ValueError, "160–8000"):
                build_command("start", dict(base, maxSegmentMs=bad))

    def test_stream_captions_passthrough_and_validation(self):
        from voxbridge.studio import build_command
        base = dict(config="installed.example", mine="es", theirs="en", mic="m",
                    headphones="h", outMode="translate", inMode="translate", consent=True)
        self.assertIn("--stream-captions", build_command("start", dict(base, streamCaptions=True)))
        self.assertNotIn("--stream-captions", build_command("start", base))
        with self.assertRaisesRegex(ValueError, "boolean"):
            build_command("start", dict(base, streamCaptions="yes"))

    def test_hex_cli_path_uses_which_then_standard_locations(self):
        from voxbridge.studio import hex_cli_path
        with patch("voxbridge.studio.shutil.which", return_value="/found/hex"):
            self.assertEqual(hex_cli_path(), "/found/hex")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with patch("voxbridge.studio.shutil.which", return_value=None):
                # Nothing installed in this home: standard locations decide.
                self.assertIsNone(hex_cli_path(home=home))
                bindir = home / ".local/bin"
                bindir.mkdir(parents=True)
                fake = bindir / "hex"
                fake.write_text("#!/bin/sh\n")
                fake.chmod(0o755)
                self.assertEqual(hex_cli_path(home=home), str(fake))
            extra = Path(tmp) / "extra-hex"
            extra.write_text("#!/bin/sh\n")
            extra.chmod(0o755)
            with patch("voxbridge.studio.shutil.which", return_value=None):
                empty = Path(tmp) / "empty-home"
                empty.mkdir()
                self.assertEqual(hex_cli_path(home=empty, extra=(str(extra),)), str(extra))

    def test_hex_and_translation_keep_glossary_and_isolation(self):
        from voxbridge.model_studio import compose
        from voxbridge.studio import build_command
        data = dict(config="hex.example", translation="installed.example", voice="voice-vault.example")
        cfg = compose(ROOT, CONFIGS, data)
        self.assertEqual(cfg["profile"], "local")
        self.assertEqual(cfg["asr"]["provider"], "hex")
        self.assertEqual(cfg["tts"]["provider"], "neutts")
        self.assertIn("manifest", cfg)
        self.assertIn("glossary", cfg)
        with self.assertRaisesRegex(ValueError, "Hex"):
            build_command("start", dict(data, strict=True))

    def test_bundle_import_and_remove_preserves_unmanaged_files(self):
        import json
        from scripts.install_models import change_bundle, VOICES
        from voxbridge.manifest import sha256, verify_manifest
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/"source", Path(tmp)/"models"
            src.mkdir()
            dst.mkdir()
            other = dst/"user.txt"
            other.write_text("preserve")
            voice = VOICES[0][1]
            for suffix in (".onnx", ".onnx.json", ".MODEL_CARD"):
                (src/(voice+suffix)).write_bytes(b"fixture")
            contents = {p.name:sha256(p) for p in src.iterdir()}
            (src/"manifest.json").write_text(json.dumps(dict(files=contents)))
            change_bundle(src,"upgrade")
            change_bundle(dst,"import",voice,src)
            self.assertEqual(verify_manifest(dst)["files"],contents)
            with self.assertRaises(ValueError):
                change_bundle(dst,"import",voice,src)
            change_bundle(dst,"remove",voice)
            self.assertEqual(list(dst.iterdir()),[other])
            (src/(voice+".onnx")).write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                change_bundle(dst,"import",voice,src)
            self.assertEqual(list(dst.iterdir()),[other])

    def test_resume_partial_opus(self):
        from scripts.install_models import download_archive, OPUS_MODELS
        import hashlib
        import io
        url = OPUS_MODELS["en-es"][0]
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"transfer.part"
            file.write_bytes(b"abc")
            response = io.BytesIO(b"def")
            response.geturl = lambda: url
            response.status = 206
            response.headers = {"Content-Range":"bytes 3-5/6"}
            with patch("urllib.request.urlopen",return_value=response) as request:
                download_archive("en-es",url,hashlib.sha256(b"abcdef").hexdigest(),file)
            self.assertEqual(request.call_args.args[0].get_header("Range"),"bytes=3-")
            self.assertEqual(file.read_bytes(),b"abcdef")

    def test_optional_whisper_variants_install_and_remove_independently(self):
        from scripts import install_models
        from voxbridge.model_studio import bundle_info, compose
        import types
        import sys
        self.assertEqual(len(install_models.DEFAULT_COMPONENTS), 5)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshot = root / "snapshot"
            snapshot.mkdir()
            for filename in ("vocabulary.txt", "model.bin", "config.json", "tokenizer.json", "README.md"):
                (snapshot / filename).write_text("fixture")
            downloads = []

            def download(**opts):
                downloads.append(opts)
                return snapshot

            hub = types.SimpleNamespace(snapshot_download=download)
            with patch.dict(sys.modules, {"huggingface_hub": hub}), patch.object(install_models, "require_model_python"):
                for size in ("tiny", "small"):
                    component = "whisper-" + size
                    self.assertNotIn(component, install_models.DEFAULT_COMPONENTS)
                    install_models.change_bundle(root / "models", "add", component)
                    repo = "Systran/faster-" + component
                    self.assertEqual(downloads[-1]["repo_id"], repo)
                    self.assertEqual(downloads[-1]["revision"], install_models.HF_REVISIONS[repo])
                    profile = compose(ROOT, CONFIGS, dict(config=component+".example",
                                      translation="installed.example", voice="installed.example"))
                    self.assertEqual(profile["asr"]["model"], "../models/"+component)
                    self.assertEqual(profile["tts"]["provider"], "piper")
            install_models.change_bundle(root / "models", "remove", "whisper-tiny")
            items = bundle_info(root)["items"]
            self.assertEqual([x["id"] for x in items if x["complete"]], ["whisper-small"])

    def test_benchmark_uses_selected_local_profile_and_preset(self):
        from voxbridge.studio import Server
        import json
        import sys
        server = Server()
        try:
            for override in (dict(config="hex.example"), dict(voice="voice-vault.example"),
                             dict(translation="cloud.example"), dict(strict=True)):
                with self.assertRaises(ValueError):
                    server.manage_models(dict(operation="benchmark", **override))
            with tempfile.TemporaryDirectory() as tmp:
                record = Path(tmp) / "record.json"
                script = ("import os,sys,json; from pathlib import Path; "
                          "p=Path(sys.argv[sys.argv.index('--config')+1]); "
                          "Path(sys.argv[1]).write_text(json.dumps([str(p),json.loads(p.read_text()),"
                          "os.environ['VOXBRIDGE_PRESET']])); print('Benchmark · test')")
                with patch("voxbridge.studio.child_command", return_value=[sys.executable,"-c",script,str(record)]):
                    server.manage_models(dict(operation="benchmark", config="whisper-small.example",
                                              preset="quality", translation="installed.example",
                                              voice="installed.example"))
                    self.assertTrue(server.speech_lock.acquire(timeout=8))
                    server.speech_lock.release()
                self.assertEqual(server.model_job["state"], "done")
                self.assertEqual(server.model_job["config"], "whisper-small.example")
                path, cfg, preset = json.loads(record.read_text())
                self.assertEqual(cfg["asr"]["model"], "../models/whisper-small")
                self.assertEqual(preset, "quality")
                self.assertFalse(Path(path).exists())
        finally:
            server.server_close()

    def test_job_interlocks_and_whitelist(self):
        from voxbridge.studio import Server
        server = Server()
        try:
            for data in ({"operation":"add","component":"../../foreign"},
                         {"operation":"add","component":"whisper-base","strict":True},
                         {"operation":"run"}):
                with self.assertRaises(ValueError):
                    server.manage_models(data)
            with server.speech_lock, self.assertRaises(ValueError):
                server.manage_models({"operation":"verify"})
            server.session.child = object()
            with self.assertRaises(ValueError):
                server.manage_models({"operation":"verify"})
            self.assertFalse(server.speech_lock.locked())
        finally:
            server.server_close()

    def test_session_snapshot_and_cleanup(self):
        import json
        from voxbridge.studio import Session
        session = Session()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/"source.wav"
            src.write_bytes(b"fixture")
            data = dict(config="hex.example",translation="installed.example",voice="voice-vault.example",
                        mine="en",theirs="es",input=str(src),output=str(Path(tmp)/"out.wav"))
            with patch("voxbridge.studio.subprocess.Popen") as popen, patch("voxbridge.studio.threading.Thread"), \
                    patch("voxbridge.studio.hex_preflight"):
                session.start("file",data)
                cmd = popen.call_args.args[0]
                snapshot = Path(cmd[cmd.index("--config")+1])
                try:
                    cfg = json.loads(snapshot.read_text())
                    self.assertEqual(cfg["asr"]["provider"],"hex")
                    self.assertEqual(cfg["tts"]["provider"],"neutts")
                    self.assertIn("glossary",cfg)
                finally:
                    session.cleanup_profile()
                self.assertFalse(snapshot.exists())

class CloneProfileTest(unittest.TestCase):
    def test_create_clone_profile_writes_config_and_validates(self):
        from voxbridge.model_studio import create_clone_profile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "configs").mkdir()
            ref = root / "my.wav"
            ref.write_bytes(b"RIFFxxxxWAVEfmt ")
            out = create_clone_profile(root, {"name": "Mi Voz", "reference": str(ref),
                                        "reference_transcript": "Hola, esta es mi voz.", "consent": True})
            self.assertTrue(out["config"].startswith("clone-mi-voz"))
            cfg = __import__("json").loads((root / "configs" / (out["config"] + ".json")).read_text())
            self.assertEqual(cfg["tts"]["provider"], "neutts")
            self.assertEqual(cfg["tts"]["consent"], "own_or_authorized_voice")
            self.assertEqual(cfg["tts"]["reference_wav"], str(ref.resolve()))
            self.assertEqual(cfg["tts"]["reference_transcript"], "Hola, esta es mi voz.")
            out2 = create_clone_profile(root, {"name": "Mi Voz", "reference": str(ref),
                                        "reference_transcript": "Hola, esta es mi voz.", "consent": True})
            self.assertNotEqual(out["config"], out2["config"])

    def test_create_clone_profile_rejects_missing_consent_or_bad_reference(self):
        from voxbridge.model_studio import create_clone_profile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "configs").mkdir()
            ref = root / "my.wav"
            ref.write_bytes(b"RIFFxxxxWAVEfmt ")
            with self.assertRaisesRegex(ValueError, "autorización"):
                create_clone_profile(root, {"name": "x", "reference": str(ref),
                                            "reference_transcript": "hola", "consent": False})
            with self.assertRaisesRegex(ValueError, "WAV"):
                bad = root / "my.mp3"
                bad.write_bytes(b"nope")
                create_clone_profile(root, {"name": "x", "reference": str(bad),
                                            "reference_transcript": "hola", "consent": True})
            with self.assertRaisesRegex(ValueError, "exista"):
                create_clone_profile(root, {"name": "x", "reference": str(root / "missing.wav"),
                                                "reference_transcript": "hola", "consent": True})



class CloneSampleTests(unittest.TestCase):
    def wav(self, seconds, rate=24000, channels=1, width=2):
        import io
        import wave
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(width)
            out.setframerate(rate)
            out.writeframes(b"\x00" * int(seconds * rate) * channels * width)
        return buffer.getvalue()

    def test_saves_valid_recording_inside_install(self):
        from voxbridge.model_studio import save_clone_sample, create_clone_profile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "configs").mkdir()
            saved = save_clone_sample(root, self.wav(7), now=0)
            self.assertEqual(saved["seconds"], 7.0)
            self.assertTrue(Path(saved["path"]).is_file())
            self.assertEqual(Path(saved["path"]).parent, (root / "voice-samples").resolve())
            again = save_clone_sample(root, self.wav(7), now=0)
            self.assertNotEqual(saved["path"], again["path"])
            profile = create_clone_profile(root, {"name": "Yo", "reference": saved["path"],
                                        "reference_transcript": "Hola, esta es mi voz.", "consent": True})
            self.assertTrue(profile["config"].startswith("clone-yo"))

    def test_rejects_bad_recordings(self):
        from voxbridge.model_studio import save_clone_sample
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for audio in (b"", b"not a wav" * 20, self.wav(1), self.wav(61), self.wav(7, rate=8000), self.wav(7, width=1)):
                with self.assertRaises(ValueError):
                    save_clone_sample(root, audio)
            self.assertFalse((root / "voice-samples").exists())


class XttsListingTests(unittest.TestCase):
    def test_xtts_is_listed_from_models_folder(self):
        from voxbridge.model_studio import bundle_info
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "models").mkdir()
            item = [x for x in bundle_info(root)["items"] if x["id"] == "neutts"][0]
            self.assertFalse(item["installed"])
            self.assertTrue(item["external"])
            (root / "models" / "neutts").mkdir()
            (root / "models" / "neutts" / "neutts-backbone-q8_0.gguf").write_bytes(b"x" * 10)
            from voxbridge.model_studio import clone_status
            folder = root / "models" / "neutts"
            for name in ("neutts-decoder-q8_0.gguf", "neutts-voice-encoder-q8_0.gguf"):
                self.assertFalse(clone_status(root)["model"])
                self.assertFalse(next(x for x in bundle_info(root)["items"] if x["id"] == "neutts")["complete"])
                (folder / name).write_bytes(b"x" * 10)
            self.assertTrue(clone_status(root)["model"])
            (folder / "neutts-decoder-q8_0.gguf").write_bytes(b"")
            self.assertFalse(clone_status(root)["model"])
            (folder / "neutts-decoder-q8_0.gguf").write_bytes(b"x" * 10)
            item = [x for x in bundle_info(root)["items"] if x["id"] == "neutts"][0]
            self.assertTrue(item["installed"] and item["complete"])
            self.assertEqual(item["bytes"], 30)

    def test_clone_model_downloads_into_models_neutts(self):
        from voxbridge.studio import Server, ROOT
        import inspect
        source = inspect.getsource(Server.manage_models)
        self.assertIn('ROOT / "models" / "neutts"', source)

    def test_clone_profile_list_and_delete(self):
        from voxbridge.model_studio import clone_profiles, delete_clone_profile, create_clone_profile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "configs").mkdir()
            (root / "voice-samples").mkdir()
            ref = root / "voice-samples" / "my.wav"
            ref.write_bytes(b"RIFFxxxxWAVEfmt ")
            outside = root / "outside.wav"
            outside.write_bytes(b"RIFFxxxxWAVEfmt ")
            create_clone_profile(root, {"name": "Otra", "reference": str(outside),
                                        "reference_transcript": "x", "consent": True})
            self.assertEqual(delete_clone_profile(root, "clone-otra"),
                             {"removed": "clone-otra", "sample_removed": False})
            self.assertTrue(outside.is_file())  # not stored by Studio: kept
            create_clone_profile(root, {"name": "Mi Voz", "reference": str(ref),
                                        "reference_transcript": "Hola, esta es mi voz.", "consent": True})
            self.assertEqual([p["id"] for p in clone_profiles(root)], ["clone-mi-voz"])
            (root / "configs" / "clone-fake.json").write_text(
                '{"tts": {"provider": "piper"}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no válido"):
                delete_clone_profile(root, "../local")
            with self.assertRaisesRegex(ValueError, "Solo se pueden eliminar"):
                delete_clone_profile(root, "clone-fake")
            with self.assertRaisesRegex(ValueError, "ya no existe"):
                delete_clone_profile(root, "clone-nadie")
            self.assertEqual(delete_clone_profile(root, "clone-mi-voz"),
                             {"removed": "clone-mi-voz", "sample_removed": True})
            self.assertFalse((root / "configs" / "clone-mi-voz.json").exists())
            self.assertEqual(clone_profiles(root), [])
            self.assertFalse(ref.exists())
            self.assertTrue((root / "configs" / "clone-fake.json").exists())

    def test_profile_alias_cannot_remove_another_voice(self):
        from voxbridge.model_studio import clone_profiles, delete_clone_profile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "configs"
            folder.mkdir()
            original = folder / "voice-clone.example.json"
            original.write_text('{"tts":{"provider":"xtts"}}')
            try:
                (folder / "clone-alias.json").symlink_to(original)
            except OSError:
                self.skipTest("symlinks unavailable")
            self.assertEqual(clone_profiles(root), [])
            with self.assertRaises(ValueError):
                delete_clone_profile(root, "clone-alias")
            self.assertTrue(original.is_file())

    def test_inventory_lists_verified_phoneme_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "configs").mkdir()
            self.assertEqual(inventory(root, {}), [])
            folder = root / "models" / "phoneme"
            folder.mkdir(parents=True)
            items = inventory(root, {})
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["id"], "phoneme.local")
            self.assertEqual(items[0]["missing"], ["phoneme"])
            for name in ("phonemes.onnx", "vocab.json", "manifest.json"):
                (folder / name).write_bytes(b"x")
            items = inventory(root, {})
            self.assertEqual(items[0]["missing"], [])
            self.assertEqual(inventory(root, {})[0]["path"], str(folder))
