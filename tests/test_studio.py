import json
import ipaddress
import os
import shutil
import signal
import subprocess
import sys
import time
import wave
import io
import threading
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from voxbridge.studio import Handler, Server, Session, build_command, list_devices

class StudioTest(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()
    def request(self, path, body=None, token=True, origin=True):
        headers = {}
        if token:
            headers["X-VoxBridge-Token"] = self.server.token
        if body is not None:
            headers["Content-Type"] = "application/json"
            if origin:
                headers["Origin"] = self.server.origin
        request = Request(self.server.origin + path, headers=headers,
                          data=None if body is None else json.dumps(body).encode())
        return urlopen(request, timeout=4)
    def upload(self, payload, options, origin=True, token=True):
        from urllib.parse import quote
        headers = {"Content-Type": "application/octet-stream",
                   "X-VoxBridge-Options": quote(json.dumps(options))}
        if token:
            headers["X-VoxBridge-Token"] = self.server.token
        if origin:
            headers["Origin"] = self.server.origin
        return urlopen(Request(self.server.origin + "/api/translate-file", data=payload,
                               headers=headers), timeout=8)

    def test_phoneme_model_job_uses_allowed_child_and_releases_lock(self):
        # Substitute inference/download only, not the command dispatcher: the
        # missing allowlist entry originally stopped this request with HTTP 400.
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("importlib.util.find_spec", return_value=object()), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            process = popen.return_value.__enter__.return_value
            progress = []
            def lines():
                yield "checkpoint: 43%|####      |\n"
                progress.append(self.server.model_job["message"])
                yield "Loading weights: 72%|#######   |\n"
                progress.append(self.server.model_job["message"])
                yield "Converting to ONNX\n"
                yield "Verifying phoneme model\n"
            process.stdout = lines()
            process.wait.return_value = 0
            with self.request("/api/manage-models",
                              dict(operation="phoneme-model", consent=True)) as response:
                self.assertEqual(response.status, 200)
            self.assertTrue(self.server.speech_lock.acquire(timeout=4))
            self.server.speech_lock.release()
            self.assertEqual(self.server.model_job["state"], "done")
            self.assertEqual(progress, ["Descargando… 43 %", "Cargando pesos… 72 %"])
            self.assertEqual(self.server.model_job["target"], str(Path(tmp) / "models/phoneme"))
            command = popen.call_args.args[0]
            self.assertTrue(command[1].endswith("scripts/create_phoneme_model.py"))
            self.assertIn("--consent", command)

    def test_phoneme_failure_preserves_actionable_error_and_unlocks(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("importlib.util.find_spec", return_value=object()), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.stdout = iter(["Install failed: download interrupted; retry\n"])
            process.wait.return_value = 1
            with self.request("/api/manage-models",
                              dict(operation="phoneme-model", consent=True)):
                pass
            self.assertTrue(self.server.speech_lock.acquire(timeout=4))
            self.server.speech_lock.release()
            self.assertEqual(self.server.model_job["state"], "error")
            self.assertIn("download interrupted", self.server.model_job["message"])

    def test_phoneme_download_requires_consent_and_installed_tools(self):
        with patch("voxbridge.studio.subprocess.Popen") as popen:
            with self.assertRaises(HTTPError):
                self.request("/api/manage-models", dict(operation="phoneme-model"))
            with patch("importlib.util.find_spec", return_value=None):
                with self.assertRaises(HTTPError) as error:
                    self.request("/api/manage-models", dict(operation="phoneme-model", consent=True))
                self.assertIn("herramientas", json.loads(error.exception.read())["error"])
            popen.assert_not_called()
        self.assertFalse(self.server.speech_lock.locked())

    def test_file_transfer_is_authenticated_and_requires_cloud_permission(self):
        for origin, token in [(False, True), (True, False)]:
            with self.assertRaises(HTTPError) as error:
                self.upload(b"abc", {}, origin, token)
            self.assertEqual(error.exception.code, 403)
        with patch("voxbridge.studio.subprocess.Popen") as popen:
            for body, data in [(b"", {}), (b"a", []),
                               (b"a", dict(config="cloud.example", mine="es", theirs="en"))]:
                with self.assertRaises(HTTPError) as error:
                    self.upload(body, data)
                self.assertEqual(error.exception.code, 400)
            popen.assert_not_called()

    def test_recogniser_picks_alone_compose_the_session_profile(self):
        for key in ("asrEs", "asrEn"):
            with patch("voxbridge.studio.build_command", return_value=["x", "--config", "c"]), \
                 patch("voxbridge.studio.compose", side_effect=ValueError("composed")) as composed:
                with self.assertRaisesRegex(ValueError, "composed"):
                    self.server.session.start("benchmark", {"config": "installed.example", key: "installed.example"})
            composed.assert_called_once()

    def test_file_transfer_returns_wav_and_removes_private_files(self):
        from pathlib import Path
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            stream.writeframes(bytes(3200))
        options = dict(config="installed.example", translation="installed.example",
                       voice="installed.example", mine="es", theirs="en",
                       input="ignore-me", output="ignore-me")
        # A tiny subprocess substitutes only for model inference in the HTTP test.
        script = ("import sys,shutil; a=sys.argv; "
                  "assert a[a.index('--source')+1]=='es' and a[a.index('--target')+1]=='en'; "
                  "shutil.copyfile(a[a.index('--input')+1],a[a.index('--output')+1])")
        with patch("voxbridge.studio.child_command", return_value=[sys.executable, "-c", script]), \
             patch("voxbridge.studio.build_command", wraps=build_command) as build:
            with self.upload(buffer.getvalue(), options) as response:
                self.assertEqual(response.headers["Content-Type"], "audio/wav")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.read(), buffer.getvalue())
            paths = build.call_args.args[1]
            self.assertNotEqual(paths["input"], "ignore-me")
            self.assertFalse(Path(paths["input"]).parent.exists())
            with self.assertRaises(HTTPError):
                self.upload(b"not audio", options)
            self.assertFalse(Path(build.call_args.args[1]["output"]).parent.exists())
            self.assertFalse(self.server.speech_lock.locked())

    def test_pick_path_auth_cancel_and_single_dialog(self):
        with self.request("/path-picker.js", token=False) as response:
            self.assertIn(b"attachPathPickers", response.read())
        url = "/api/pick-path"
        body = {"kind": "audio"}
        with patch("voxbridge.studio.pick_path", return_value=None) as picker:
            for token, origin in [(True, False), (False, True)]:
                with self.assertRaises(HTTPError) as error:
                    self.request(url, body, token, origin)
                self.assertEqual(error.exception.code, 403)
            with self.server.picker_lock, self.assertRaises(HTTPError) as error:
                self.request(url, body)
            self.assertEqual(error.exception.code, 409)
            with self.assertRaises(HTTPError) as error:
                self.request(url, dict(body, path="/tmp"))
            self.assertEqual(error.exception.code, 400)
            picker.assert_not_called()
            with self.request(url, body) as response:
                self.assertIsNone(json.load(response)["path"])
            picker.assert_called_once_with("audio")
            picker.side_effect = ValueError("Cancelado")
            with self.assertRaises(HTTPError):
                self.request(url, body)
            self.assertFalse(self.server.picker_lock.locked())
            picker.side_effect = None
            picker.return_value = "/audio/Reunión 1.wav"
            with self.request(url, body) as response:
                self.assertEqual(json.load(response)["path"], picker.return_value)
                self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_hex_status_needs_token_and_only_reports_command_presence(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/hex-status", token=False)
        self.assertEqual(error.exception.code, 403)
        for path in (None, "/private/path/hex"):
            with patch("voxbridge.studio.hex_cli_path", return_value=path) as detect, \
                 patch("voxbridge.studio.hex_catalog") as catalog:
                with self.request("/api/hex-status") as response:
                    self.assertEqual(json.load(response), {"cli": bool(path)})
                detect.assert_called_once_with()
                catalog.assert_not_called()

    def test_assets_and_status(self):
        with self.request("/", token=False) as response:
            self.assertIn(b"VoxBridge", response.read())
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        with self.request("/api/status") as response:
            self.assertEqual(json.load(response)["status"], "idle")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        with self.request("/favicon.svg", token=False) as response:
            self.assertEqual(response.headers["Content-Type"], "image/svg+xml")
            self.assertTrue(response.read().startswith(b"<svg"))

    def test_history_location_requires_auth_and_does_not_create_history(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/history-location", token=False)
        self.assertEqual(error.exception.code, 403)
        path = Path("/not-created/history/meetings.sqlite")
        with patch("voxbridge.studio.default_db", return_value=path):
            with self.request("/api/history-location") as response:
                self.assertEqual(json.load(response), {"path": str(path)})

    def test_microphone_endpoint_requires_authorized_active_session(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/session-microphone", {"muted": True}, token=False)
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.request("/api/session-microphone", {"muted": True, "session_id": "expired"})
        self.assertEqual(error.exception.code, 400)

    def test_reply_swallows_client_disconnects(self):
        class DeadPipe:
            def __init__(self, error):
                self.error = error
            def write(self, data):
                raise self.error
        for error in (BrokenPipeError, ConnectionResetError):
            handler = Handler.__new__(Handler)
            handler.request_version = "HTTP/1.1"
            handler.requestline = "GET /test HTTP/1.1"
            handler._headers_buffer = []
            handler.wfile = DeadPipe(error)
            handler.reply(200, {"ok": True})

    def test_token_origin_and_host(self):
        for path, body, token, origin in [("/api/status", None, False, True),
                                          ("/api/clear", {}, False, True),
                                          ("/api/clear", {}, True, False)]:
            with self.assertRaises(HTTPError) as context:
                self.request(path, body, token, origin)
            self.assertEqual(context.exception.code, 403)
        with self.assertRaises(HTTPError) as context:
            urlopen(Request(self.server.origin + "/", headers={"Host": "example.com"}))
        self.assertEqual(context.exception.code, 403)
    def test_clear_and_capture_authorization(self):
        with self.server.session.lock:
            self.server.session.append("caption", channel=0, original="hello", translated="hola")
        with self.request("/api/clear", {}) as response:
            self.assertEqual(json.load(response)["events"], [])
        with self.assertRaises(HTTPError) as context:
            self.request("/api/start", {"config":"installed.example","mine":"es","theirs":"en"})
        self.assertEqual(context.exception.code, 400)
    def test_command_no_raw_audio_without_confirmation(self):
        config = dict(config="installed.example", mine="es", theirs="en", consent=True,
                      mic="mic", headphones="out", outMode="translate", inMode="captions",
                      captions=True)
        with patch("voxbridge.studio.LIVE_SUPPORTED", True), patch("voxbridge.studio.sys.platform", "linux"):
            with self.assertRaisesRegex(ValueError, "original-audio"):
                build_command("start", config)
            config["original"] = True
            cmd = build_command("start", config)
            self.assertIn("--json-events", cmd)
            self.assertIn("--confirm-original-audio", cmd)
            config["inMode"] = "translate"
            self.assertNotIn("--confirm-original-audio", build_command("start", config))
    def test_live_route_and_level_events_do_not_evict_captions(self):
        session=Session()
        prefix="voxbridge_"+"a"*32
        lines=["ACTIVE — phrase interpretation",
               "VB_EVENT "+json.dumps({"type":"call_routes","microphone":prefix+"_microphone","speaker":prefix+"_call_audio"}),
               "VB_EVENT "+json.dumps({"type":"caption","channel":0,"original":"Hola","translated":"Hello"}),
               *["VB_EVENT "+json.dumps({"type":"levels","peaks":[1000,0]})]*600,
               "VB_EVENT "+json.dumps({"type":"levels","peaks":[-1,0]})]
        class Child:
            stdout=io.StringIO("\n".join(lines))
            def wait(self):
                self.active=session.snapshot()
                return 0
        child=Child()
        session.status="starting"
        session.read(child)
        self.assertEqual(child.active["call_routes"]["speaker"],prefix+"_call_audio")
        self.assertEqual(child.active["levels"],[1000,0])
        self.assertEqual(len([e for e in session.events if e["kind"]=="caption"]),1)
        self.assertIsNone(session.snapshot()["call_routes"])
        self.assertIsNone(session.snapshot()["levels"])
    def test_structured_diagnostics_and_independent_clear(self):
        session=Session()
        session.operation="start"
        session.status="starting"
        class Child:
            stdout=io.StringIO("\n".join([
                'VB_EVENT {"type":"diagnostic","code":"engine_loading"}',
                'VB_EVENT {"type":"diagnostic","code":"engine_ready","audio_streaming":true}',
                'ACTIVE — phrase interpretation',
                'Call speaker: voxbridge_test_call_audio',
                'Cleanup warning: test warning',
                'VoxBridge: device unavailable',
                'VB_EVENT {"type":"caption","channel":0,"original":"private","translated":"privado"}',
                'VB_EVENT {"type":"metrics","channel":0,"asr_ms":24,"latency_ms":55,"first_audio_ms":310}',
                'VB_EVENT {"type":"caption","channel":1,"original":"private broken event"}',
            ]))
            def wait(self):return 1
        session.read(Child())
        logs=[e for e in session.events if e["kind"]=="log"]
        self.assertEqual([e["code"] for e in logs[:4]],
                         ["engine_loading","engine_ready","capture_active","route_speaker"])
        self.assertEqual([e["level"] for e in logs[:6]],
                         ["info","success","success","info","warning","error"])
        # The ready diagnostic carries the real streaming capability.
        self.assertIs(logs[1]["audio_streaming"],True)
        metrics=[e for e in session.events if e["kind"]=="metrics"]
        self.assertEqual(metrics[0]["first_audio_ms"],310)
        self.assertEqual(logs[-1]["exit_code"],1)
        self.assertNotIn("private broken event",json.dumps(logs))
        self.assertEqual(session.status,"error")
        session.clear_diagnostics()
        self.assertEqual([e["kind"] for e in session.events],["caption"])
        session.log("Keep this log")
        session.clear()
        self.assertEqual([e["kind"] for e in session.events],["log"])

    def test_file_result_is_marked_private(self):
        session=Session()
        session.operation="file"
        class Child:
            stdout=io.StringIO('{"original":"private","translated":"privado"}')
            def wait(self):return 0
        session.read(Child())
        events=session.snapshot()["events"]
        self.assertTrue(events[0]["sensitive"])
        self.assertEqual(events[0]["component"],"result")
        self.assertFalse(events[-1]["sensitive"])

    def test_clear_diagnostics_endpoint_preserves_captions(self):
        with self.server.session.lock:
            self.server.session.log("test")
            self.server.session.append("caption",channel=0,original="Hola",translated="Hello")
        with self.request("/api/clear-diagnostics",{}) as response:
            self.assertEqual([e["kind"] for e in json.load(response)["events"]],["caption"])

    def test_stop_escalates_when_child_ignores_the_signal(self):
        session=Session()
        session.operation="start"
        class Stubborn:
            def __init__(self):
                self.signals,self.terminations,self.kills=[],0,0
            def poll(self):return None
            def send_signal(self,sig):self.signals.append(sig)
            def wait(self,timeout=None):raise subprocess.TimeoutExpired(cmd="bridge",timeout=timeout or 0)
            def terminate(self):self.terminations+=1
            def kill(self):self.kills+=1
        child=Stubborn()
        with session.lock:
            session.child,session.status=child,"active"
            session.last_contact=time.monotonic()
        session.stop()
        deadline=time.monotonic()+2
        while (child.terminations,child.kills)!=(1,1) and time.monotonic()<deadline:
            time.sleep(0.05)
        self.assertEqual(child.signals,[signal.SIGINT])
        self.assertEqual((child.terminations,child.kills),(1,1))

    def test_start_is_rejected_while_a_child_runs(self):
        session=Session()
        with session.lock:
            session.child=object()
        with self.assertRaisesRegex(ValueError,"Stop the current operation"):
            session.start("hex",{"input":"meeting.wav"})

    def test_device_discovery_timeout_is_reported_cleanly(self):
        with patch("voxbridge.studio.LIVE_SUPPORTED",True), \
             patch("voxbridge.studio.subprocess.run",
                   side_effect=subprocess.TimeoutExpired(cmd="bridge",timeout=12)):
            with self.assertRaisesRegex(ValueError,"timed out"):
                list_devices()

    def test_content_session_is_explicit_and_never_opens_mic(self):
        data=dict(config="installed.example",mine="es",theirs="en",consent=True,
                  sessionMode="listen",outMode="translate",inMode="translate",
                  mic="must-not-open",headphones="physical",echoDelay=60,captions=True)
        with patch("voxbridge.studio.LIVE_SUPPORTED",True),patch("voxbridge.studio.sys.platform","linux"):
            cmd=build_command("start",data)
            self.assertIn("--listen-only",cmd)
            self.assertNotIn("--mic",cmd)
            self.assertNotIn("--echo-delay-ms",cmd)
            self.assertEqual(cmd[cmd.index("--out-mode")+1],"mute")
            data["inMode"]="captions"
            with self.assertRaisesRegex(ValueError,"original-audio"):
                build_command("start",data)
        with patch("voxbridge.studio.LIVE_SUPPORTED",True),patch("voxbridge.studio.sys.platform","win32"):
            with self.assertRaisesRegex(ValueError,"requires Linux"):
                build_command("start",data)

    def test_voice_practice_rejects_cloud_and_strict(self):
        with patch("voxbridge.offline.shutil.which",return_value=None):
            for config, strict in [("cloud.example", False), ("flite-en", True)]:
                with self.assertRaises(HTTPError) as context:
                    self.request("/api/speak", {"config":config, "language":"en", "text":"Hello", "strict":strict})
                self.assertEqual(context.exception.code, 400)
    def test_real_voice_practice(self):
        if not sys.platform.startswith("linux") or not shutil.which("ffmpeg"):
            self.skipTest("Flite requires Linux FFmpeg")
        filters = subprocess.run(["ffmpeg","-filters"],capture_output=True,text=True).stdout
        if "flite" not in filters:
            self.skipTest("FFmpeg lacks Flite")
        with self.request("/api/speak", {"config":"flite-en","language":"en","text":"I have no blockers today."}) as response:
            self.assertEqual(response.headers.get_content_type(), "audio/wav")
            with wave.open(io.BytesIO(response.read())) as wav:
                self.assertEqual(wav.getframerate(),16000)
                self.assertEqual(wav.getnchannels(),1)
                self.assertGreater(wav.getnframes(),8000)
    def test_cloud_requires_consent_and_strict_is_local(self):
        config = dict(config="cloud.example", mine="es", theirs="en", consent=True,
                      mic="mic", headphones="out", outMode="translate", inMode="translate")
        with self.assertRaisesRegex(ValueError, "cloud permission"):
            build_command("start", config)
        config.update(cloud=True, strict=True)
        with self.assertRaisesRegex(ValueError, "Strict isolation"):
            build_command("start", config)

    def test_info_reports_the_audio_backend(self):
        with self.request("/api/info") as response:
            self.assertIn("backend", json.load(response))

    def test_server_endpoint_requires_token_and_reports_loopback(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/server", token=False)
        self.assertEqual(error.exception.code, 403)
        with self.request("/api/server") as response:
            body = json.load(response)
        self.assertTrue(body["origin"].startswith("http://127.0.0.1:"))
        self.assertEqual(body["scope"], "loopback")
        self.assertTrue(body["started"])
        self.assertIsInstance(body["signaling"]["installed"], bool)
        self.assertFalse(body["signaling"]["running"])

    def test_signaling_start_validates_input_before_spawning(self):
        with patch("voxbridge.studio.subprocess.Popen") as popen:
            with patch("voxbridge.studio.signaling_installed", return_value=False):
                with self.assertRaises(HTTPError) as error:
                    self.request("/api/signaling-start", {"port": 9443})
                self.assertIn("señalización", json.loads(error.exception.read())["error"])
            with patch("voxbridge.studio.signaling_installed", return_value=True):
                invalid = [{"port": 0}, {"port": "9443"}, {"port": 70000},
                           {"bind": "192.168.1.10"},
                           {"bind": "no-es-una-ip"},
                           {"tlsCert": "/nonexistent/cert.pem"},
                           {"tlsCert": "/nonexistent/cert.pem", "tlsKey": "/nonexistent/key.pem"},
                           {"bind": "127.0.0.1", "inference": "desconocido"}]
                for body in invalid:
                    with self.subTest(body=body), self.assertRaises(HTTPError) as error:
                        self.request("/api/signaling-start", body)
                    self.assertEqual(error.exception.code, 400)
                with patch("voxbridge.studio.certs_installed", return_value=False):
                    with self.assertRaises(HTTPError) as error:
                        self.request("/api/signaling-start",
                                     {"bind": "192.168.1.10", "expose": True})
                    self.assertIn("certificados", json.loads(error.exception.read())["error"])
            popen.assert_not_called()

    def test_signaling_inference_requires_a_local_profile(self):
        with patch("voxbridge.studio.subprocess.Popen") as popen, \
                patch("voxbridge.studio.signaling_installed", return_value=True):
            with self.assertRaises(HTTPError) as error:
                self.request("/api/signaling-start", {"inference": "cloud.example"})
            self.assertIn("local", json.loads(error.exception.read())["error"])
            popen.assert_not_called()

    def test_signaling_inference_rejects_incomplete_profiles_before_spawning(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.CONFIGS", {"glossary.example": "configs/glossary.example.json",
                                                   "partial.example": "configs/partial.example.json"}), \
                patch("voxbridge.studio.signaling_installed", return_value=True), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            (Path(tmp) / "configs").mkdir()
            # Not a provider config at all: only a glossary mapping.
            (Path(tmp) / "configs/glossary.example.json").write_text('{"en-es": {}}')
            (Path(tmp) / "configs/partial.example.json").write_text(
                '{"profile": "local", "asr": {"model": "../models/whisper-base"}}')
            (Path(tmp) / "models/whisper-base").mkdir(parents=True)
            for name in ("model.bin", "config.json", "tokenizer.json"):
                (Path(tmp) / "models/whisper-base" / name).write_bytes(b"x")
            for name, expected in (("glossary.example", "transcripción"),
                                   ("partial.example", "traducción")):
                with self.subTest(name=name), self.assertRaises(HTTPError) as error:
                    self.request("/api/signaling-start", {"inference": name})
                self.assertIn(expected, json.loads(error.exception.read())["error"])
            popen.assert_not_called()
            self.assertFalse((Path(tmp) / "signaling-admin.token").exists())

    def test_info_lists_only_mobile_ready_configs(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.CONFIGS", {"ready.example": "configs/ready.example.json",
                                                   "broken.example": "configs/broken.example.json",
                                                   "cloud.example": "configs/cloud.example.json"}):
            (Path(tmp) / "configs").mkdir()
            (Path(tmp) / "configs/ready.example.json").write_text(json.dumps({
                "profile": "local",
                "asr": {"model": "../models/whisper-base"},
                "translation": {"en-es": {"model": "../models/en-es/ct2"}},
                "tts": {"provider": "piper", "voices": {"en": "../models/en.onnx"}}}))
            (Path(tmp) / "configs/broken.example.json").write_text('{"profile": "local"}')
            (Path(tmp) / "configs/cloud.example.json").write_text('{"profile": "hybrid"}')
            (Path(tmp) / "models/whisper-base").mkdir(parents=True)
            for name in ("model.bin", "config.json", "tokenizer.json"):
                (Path(tmp) / "models/whisper-base" / name).write_bytes(b"x")
            (Path(tmp) / "models/en-es/ct2").mkdir(parents=True)
            (Path(tmp) / "models/en-es/ct2/model.bin").write_bytes(b"x")
            (Path(tmp) / "models/en.onnx").write_bytes(b"x")
            with self.request("/api/info") as response:
                info = json.load(response)
            self.assertEqual(info["mobile_configs"], ["ready.example"])

    def test_mobile_actions_wait_until_the_server_is_ready(self):
        # The child process needs minutes to load big profiles before the
        # socket exists; pairing and passes must refuse with a clear message.
        self.server.signaling_admin = "a" * 32
        self.server.signaling_meta = dict(bind="192.168.1.5", port=9443, mobileAccess=True,
                                          origin="https://192.168.1.5:9443", ready=False)
        with self.assertRaises(HTTPError) as error:
            self.request("/api/pair", {"op": "invite"})
        self.assertIn("iniciando", json.loads(error.exception.read())["error"])
        with self.assertRaises(HTTPError) as error:
            self.request("/api/mobile-pass", {"kind": "listener", "consent": True})
        self.assertIn("iniciando", json.loads(error.exception.read())["error"])
        with self.request("/api/pair", {"op": "sync"}) as response:
            self.assertEqual(json.load(response), {"devices": [], "active": "", "invited": False})
        self.server.signaling_meta["ready"] = True
        with self.request("/api/pair", {"op": "sync"}) as response:
            self.assertEqual(json.load(response), {"devices": [], "active": "", "invited": False})

    def test_signaling_start_and_stop_manage_the_private_admin_token(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.signaling_installed", return_value=True), \
                patch("voxbridge.studio.lan_ip", return_value="192.168.1.50"), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            (Path(tmp) / "configs").mkdir()
            (Path(tmp) / "configs/installed.example.json").write_text(json.dumps({
                "profile": "local",
                "asr": {"model": "../models/whisper-base"},
                "translation": {"en-es": {"model": "../models/en-es/ct2"}},
                "tts": {"provider": "piper", "voices": {"en": "../models/en.onnx"}}}))
            models = Path(tmp) / "models"
            (models / "whisper-base").mkdir(parents=True)
            for name in ("model.bin", "config.json", "tokenizer.json"):
                (models / "whisper-base" / name).write_bytes(b"x")
            (models / "en-es" / "ct2").mkdir(parents=True)
            (models / "en-es" / "ct2" / "model.bin").write_bytes(b"x")
            (models / "en.onnx").write_bytes(b"x")
            child = popen.return_value
            state = {"dead": False}
            child.poll.side_effect = lambda: 0 if state["dead"] else None
            child.terminate.side_effect = lambda: state.update(dead=True)
            child.stderr = io.StringIO("")
            with self.request("/api/signaling-start",
                              {"port": 9443, "inference": "installed.example"}) as response:
                status = json.load(response)
            self.assertTrue(status["running"])
            self.assertEqual(status["url"], "http://127.0.0.1:9443/mobile/")
            self.assertEqual(status["bind"], "127.0.0.1")
            self.assertEqual(status["lanIp"], "192.168.1.50")
            command = popen.call_args.args[0]
            self.assertEqual(command[:3], [sys.executable, "-m", "voxbridge.signaling"])
            self.assertEqual(command[command.index("--bind") + 1], "127.0.0.1")
            self.assertEqual(command[command.index("--port") + 1], "9443")
            self.assertEqual(command[command.index("--inference-config") + 1],
                             str(Path(tmp) / "configs/installed.example.json"))
            token_path = Path(tmp) / "signaling-admin.token"
            self.assertTrue(token_path.is_file())
            self.assertGreaterEqual(len(token_path.read_text(encoding="utf-8")), 32)
            if os.name != "nt":
                self.assertEqual(token_path.stat().st_mode & 0o077, 0)
            with self.assertRaises(HTTPError):
                self.request("/api/signaling-start", {"port": 9443})
            with self.request("/api/signaling-stop", {}) as response:
                status = json.load(response)
            self.assertFalse(status["running"])
            self.assertIsNone(status["error"])
            child.terminate.assert_called_once()
            self.assertFalse(token_path.exists())

    def test_signaling_status_surfaces_child_failure_and_cleans_the_token(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.signaling_installed", return_value=True), \
                patch("voxbridge.studio.lan_ip", return_value=None), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            child = popen.return_value
            child.stderr = io.StringIO("usage: signaling [-h]\nsignaling: error: Invalid port\n")
            child.poll.return_value = 2
            child.returncode = 2
            with self.request("/api/signaling-start", {}):
                pass
            with self.request("/api/server") as response:
                status = json.load(response)["signaling"]
            self.assertFalse(status["running"])
            self.assertIn("Invalid port", status["error"])
            self.assertFalse((Path(tmp) / "signaling-admin.token").exists())

    def test_signaling_stop_requires_a_running_server(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/signaling-stop", {})
        self.assertEqual(error.exception.code, 400)

    def test_mobile_pass_scope_and_revocation(self):
        admin = "z"*64
        identifier, secret = "a"*32, "b"*43
        self.server.signaling_admin = admin
        self.server.signaling_meta = dict(mobileAccess=True, bind="192.168.1.5", port=9443, ready=True)
        with patch("voxbridge.studio.http.client.HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 201
            response.read.return_value = json.dumps(dict(room=identifier, credentials={"listener":secret}, expires_in=1200)).encode()
            for body in ({"kind":"listener"},{"consent":True,"kind":"mic"},{"consent":True,"kind":"caller"}):
                with self.assertRaises(HTTPError) as denied:
                    self.request("/api/mobile-pass",body)
                self.assertEqual(denied.exception.code,400)
            https.assert_not_called()
            with self.request("/api/mobile-pass",{"kind":"listener","consent":True}) as reply:
                ticket=json.load(reply)
            self.assertEqual(ticket["pass"], identifier+"."+secret)
            self.assertNotIn(admin,json.dumps(ticket))
            self.assertNotIn(secret,str(self.server.mobile_passes))
            self.assertEqual(https.return_value.request.call_args.args,("POST","/listeners"))
            response.status=200
            response.read.return_value=b'{"closed":true}'
            with self.request("/api/mobile-revoke",{"id":identifier,"consent":True}) as reply:
                self.assertTrue(json.load(reply)["revoked"])
            self.assertEqual(https.return_value.request.call_args.args,("DELETE","/rooms/"+identifier))
            self.assertEqual(self.server.mobile_passes,{})

    def test_mobile_mic_requires_local_inference_and_explicit_lan(self):
        with patch("voxbridge.studio.signaling_installed",return_value=True):
            with self.assertRaises(HTTPError) as error:
                self.request("/api/signaling-start",{"meetingMic":True})
            self.assertEqual(error.exception.code,400)

    def test_signaling_room_requires_a_running_server(self):
        with self.assertRaises(HTTPError) as error:
            self.request("/api/signaling-room", {})
        self.assertEqual(error.exception.code, 400)

    def test_signaling_room_returns_both_invitations(self):
        class Response:
            def __init__(self, payload):
                self.payload = json.dumps(payload).encode()
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                return self.payload
        payload = {"room": "room-1", "expires_in": 1200,
                   "credentials": {"caller": "c1", "callee": "c2"}}
        with patch("voxbridge.studio.subprocess.Popen") as popen, \
                patch("voxbridge.studio.signaling_installed", return_value=True), \
                patch("voxbridge.studio.lan_ip", return_value=None), \
                patch("urllib.request.urlopen") as urlopen:
            popen.return_value.poll.return_value = None
            popen.return_value.stderr = io.StringIO("")
            urlopen.return_value = Response(payload)
            with self.request("/api/signaling-start", {"port": 19443}):
                pass
            self.server.signaling_meta["ready"] = True
            with self.request("/api/signaling-room", {}) as response:
                room = json.load(response)
        self.assertEqual(room, {"room": "room-1", "expires_in": 1200,
                                "caller": "c1", "callee": "c2"})
        request = urlopen.call_args.args[0]
        self.assertTrue(request.headers["Authorization"].startswith("Bearer "))
        self.assertEqual(request.full_url, "http://127.0.0.1:19443/rooms")

    def test_signaling_install_requires_consent_and_runs_pip(self):
        with patch("voxbridge.studio.subprocess.run") as run, \
                patch("voxbridge.studio.signaling_installed", return_value=True):
            with self.assertRaises(HTTPError):
                self.request("/api/signaling-install", {})
            with tempfile.TemporaryDirectory() as tmp, \
                    patch("voxbridge.studio.ROOT", Path(tmp)):
                with self.assertRaises(HTTPError) as error:
                    self.request("/api/signaling-install", {"consent": True})
                self.assertIn("locks/signaling.txt", json.loads(error.exception.read())["error"])
                (Path(tmp) / "locks").mkdir()
                (Path(tmp) / "locks/signaling.txt").write_text("aiohttp\n")
                run.return_value.returncode = 0
                run.return_value.stdout = "Successfully installed"
                with self.request("/api/signaling-install", {"consent": True}) as response:
                    self.assertTrue(json.load(response)["installed"])
            command = run.call_args.args[0]
            self.assertEqual(command[:4], [sys.executable, "-m", "pip", "install"])
            self.assertIn("--require-hashes", command)
            self.assertEqual(command[command.index("-r") + 1], str(Path(tmp) / "locks/signaling.txt"))
            run.return_value.returncode = 1
            run.return_value.stdout = "ERROR: could not find a version"
            with self.assertRaises(HTTPError) as error:
                self.request("/api/signaling-install", {"consent": True})
            self.assertIn("could not find a version", json.loads(error.exception.read())["error"])

    def test_signaling_lan_start_generates_a_local_certificate_chain(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.subprocess.Popen") as popen:
            popen.return_value.poll.return_value = None
            popen.return_value.stderr = io.StringIO("")
            with self.request("/api/signaling-start",
                              {"bind": "192.168.1.10", "expose": True}) as response:
                status = json.load(response)
            self.assertTrue(status["running"])
            self.assertEqual(status["caUrl"], "https://192.168.1.10:9443/ca.crt")
            command = popen.call_args.args[0]
            cert = Path(command[command.index("--tls-cert") + 1])
            key = Path(command[command.index("--tls-key") + 1])
            ca = Path(command[command.index("--ca-pem") + 1])
            self.assertTrue(cert.is_file() and key.is_file() and ca.is_file())
            if os.name != "nt":
                self.assertEqual(key.stat().st_mode & 0o077, 0)
                # The CA and leaf are public by definition; keep them unwritable.
                self.assertEqual(ca.stat().st_mode & 0o022, 0)
                self.assertEqual(cert.stat().st_mode & 0o022, 0)
            from cryptography import x509
            leaf = x509.load_pem_x509_certificate(cert.read_bytes())
            ca_cert = x509.load_pem_x509_certificate(ca.read_bytes())
            leaf.verify_directly_issued_by(ca_cert)
            sans = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn(ipaddress.ip_address("192.168.1.10"),
                          sans.get_values_for_type(x509.IPAddress))
            self.assertLess(leaf.not_valid_after_utc - leaf.not_valid_before_utc,
                            timedelta(days=398))
            with self.request("/api/signaling-ca") as response:
                self.assertIn("BEGIN CERTIFICATE", json.load(response)["pem"])
            with self.request("/api/signaling-ca-qr") as response:
                self.assertTrue(json.load(response)["qr"].startswith("data:image/png;base64,"))
            with self.request("/api/signaling-stop", {}):
                pass
            first = cert.stat().st_mtime_ns
            with self.request("/api/signaling-start",
                              {"bind": "192.168.1.10", "expose": True}):
                pass
            self.assertEqual(cert.stat().st_mtime_ns, first)  # the leaf is reused

    def test_cert_install_requires_consent_and_installs_the_lock(self):
        with patch("voxbridge.studio.subprocess.run") as run, \
                patch("voxbridge.studio.certs_installed", return_value=True):
            with self.assertRaises(HTTPError):
                self.request("/api/cert-install", {})
            with tempfile.TemporaryDirectory() as tmp, \
                    patch("voxbridge.studio.ROOT", Path(tmp)):
                with self.assertRaises(HTTPError) as error:
                    self.request("/api/cert-install", {"consent": True})
                self.assertIn("locks/cert.txt", json.loads(error.exception.read())["error"])
                (Path(tmp) / "locks").mkdir()
                (Path(tmp) / "locks/cert.txt").write_text("cryptography\n")
                run.return_value.returncode = 0
                run.return_value.stdout = "ok"
                with self.request("/api/cert-install", {"consent": True}) as response:
                    self.assertTrue(json.load(response)["installed"])
            self.assertEqual(run.call_args.args[0][:4],
                             [sys.executable, "-m", "pip", "install"])

    def test_frozen_package_declines_the_clone_runtime_clearly(self):
        with patch("voxbridge.studio.frozen", return_value=True), \
                patch("voxbridge.studio.clone_runtime_available", return_value=False):
            for operation in ("clone-engine", "clone-model", "phoneme-engine", "phoneme-model"):
                with self.subTest(operation=operation), self.assertRaises(HTTPError) as error:
                    self.request("/api/manage-models", {"operation": operation, "consent": True})
                self.assertIn("paquete instalado", json.loads(error.exception.read())["error"])

    def test_info_reports_frozen(self):
        with self.request("/api/info") as response:
            info = json.load(response)
        self.assertIn("frozen", info)
        self.assertIn("cloneRuntime", info)

    def test_clone_variant_declines_engine_install_but_allows_model_consent(self):
        with patch("voxbridge.studio.frozen", return_value=True), \
                patch("voxbridge.studio.clone_runtime_available", return_value=True):
            with self.assertRaises(HTTPError) as error:
                self.request("/api/manage-models", {"operation": "clone-engine", "consent": True})
            self.assertIn("ya incluye", json.loads(error.exception.read())["error"])
            with self.assertRaises(HTTPError) as error:
                self.request("/api/manage-models", {"operation": "clone-model"})
            self.assertIn("licencia", json.loads(error.exception.read())["error"])

    def test_clone_model_download_runs_through_a_child_module(self):
        with patch("voxbridge.studio.subprocess.Popen") as popen:
            with tempfile.TemporaryDirectory() as tmp, patch("voxbridge.studio.ROOT", Path(tmp)):
                process = popen.return_value.__enter__.return_value
                process.stdout = iter([])
                process.wait.return_value = 0
                with self.request("/api/manage-models",
                                  {"operation": "clone-model", "consent": True}):
                    pass
                deadline = time.monotonic() + 5
                while self.server.model_job["state"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.05)
            self.assertEqual(self.server.model_job["state"], "done")
            command = popen.call_args.args[0]
            self.assertEqual(command[1:3], ["-m", "voxbridge.clone_download"])
            self.assertEqual(command[command.index("--target") + 1],
                             str(Path(tmp) / "models/neutts"))

    def test_reveal_models_opens_the_models_folder(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.studio.ROOT", Path(tmp)), \
                patch("voxbridge.studio.reveal_folder") as reveal:
            with self.request("/api/reveal-models", {}):
                pass
        reveal.assert_called_once_with(Path(tmp) / "models")

    def test_history_enroll_creates_keyring_profile_from_the_ui(self):
        class Ring:
            def __init__(self):
                self.secrets = {}
            def get_password(self, service, user):
                return self.secrets.get(user)
            def set_password(self, service, user, key):
                self.secrets[user] = key
        with tempfile.TemporaryDirectory() as tmp, \
                patch("voxbridge.history.default_db", return_value=Path(tmp) / "history.sqlite"), \
                patch("voxbridge.voice_vault.trusted_keyring", return_value=Ring()):
            with self.assertRaises(HTTPError):
                self.request("/api/history-enroll", {"profile": "bad name!"})
            with self.request("/api/history-enroll", {"profile": "reunion-1"}) as response:
                self.assertTrue(json.load(response)["ok"])
            self.assertTrue((Path(tmp) / "history.sqlite").is_file())
            with self.assertRaises(HTTPError):
                self.request("/api/history-enroll", {"profile": "reunion-1"})

    def test_cloud_key_endpoints_never_echo_the_secret(self):
        class Ring:
            def __init__(self):
                self.secret = None
            def get_password(self, service, user):
                return self.secret
            def set_password(self, service, user, key):
                self.secret = key
            def delete_password(self, service, user):
                self.secret = None
        ring = Ring()
        with patch("voxbridge.voice_vault.trusted_keyring", return_value=ring):
            with self.request("/api/cloud-key", {"key": "sk-secret-123"}) as response:
                body = json.load(response)
                self.assertEqual(body["key_source"], "keyring")
                self.assertNotIn("sk-secret-123", json.dumps(body))
            with self.request("/api/cloud-config") as response:
                self.assertEqual(json.load(response)["key_source"], "keyring")
            with self.assertRaises(HTTPError):
                self.request("/api/cloud-key", {"key": ""})
            with self.request("/api/cloud-key-remove", {}) as response:
                self.assertIsNone(json.load(response)["key_source"])

if __name__ == "__main__":
    unittest.main()
