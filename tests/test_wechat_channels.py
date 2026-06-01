from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import transcribe


class WeChatChannelsHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, payload: dict[str, object]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        payload = json.loads(body.decode("utf-8")) if body else {}

        if self.path == "/api/task/create_channels":
            if payload.get("url") != "https://weixin.qq.com/sph/demo":
                self._send_json({"code": 400, "msg": "unexpected url"})
                return
            self._send_json({"code": 0, "data": {"id": "task-1"}})
            return

        self.send_error(404)

    def do_GET(self) -> None:
        if self.path.startswith("/api/task/list"):
            self._send_json(
                {
                    "code": 0,
                    "data": {
                        "list": [
                            {
                                "id": "task-1",
                                "status": "done",
                                "name": "wechat-demo.mp4",
                            }
                        ]
                    },
                }
            )
            return

        if self.path == "/file?id=task-1":
            data = b"fake media"
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_error(404)


class WeChatChannelsTests(unittest.TestCase):
    def test_detects_wechat_channels_urls(self) -> None:
        self.assertTrue(transcribe.is_wechat_channels_url("https://weixin.qq.com/sph/demo"))
        self.assertTrue(
            transcribe.is_wechat_channels_url(
                "https://channels.weixin.qq.com/finder-preview/pages/sph?id=demo"
            )
        )
        self.assertFalse(transcribe.is_wechat_channels_url("https://youtu.be/demo"))

    def test_downloads_wechat_channels_task_file_from_local_api(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), WeChatChannelsHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        api_base = f"http://127.0.0.1:{server.server_port}"

        try:
            with tempfile.TemporaryDirectory() as temp_name:
                media = transcribe.download_wechat_channels_media(
                    "https://weixin.qq.com/sph/demo",
                    Path(temp_name),
                    api_base=api_base,
                    timeout_seconds=2,
                    poll_interval_seconds=0.01,
                    postprocess_delay_seconds=0,
                )
                self.assertEqual(media.name, "wechat-demo.mp4")
                self.assertEqual(media.read_bytes(), b"fake media")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
