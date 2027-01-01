"""Live evidence is pinned to the selected receipts and verified delivery bytes."""
import hashlib
import json
from pathlib import Path
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from mathpaperverifier import readmodel
from mathpaperverifier.cli import serve
from mathpaperverifier.core.contracts import ContractError


class ObserverSnapshots(TestCase):
    def setUp(self):
        self.run = Path(self.enterContext(TemporaryDirectory()))
        self.store = self.enterContext(patch.object(readmodel, "Store")).return_value
        self.cache = {}

    def snapshot(self, job, raw=b'{}'):
        manifest = dict(sha256="selected", files={"reader-data.json": dict(sha256=hashlib.sha256(raw).hexdigest())})
        self.store.jobs.return_value = [dict(id=job, state="done", spec=dict(options={}), artifact_manifest=manifest)]
        self.store.completed.return_value = {job: dict(manifest=manifest, artifact=str(self.run))}
        return readmodel.selection(self.run)[2]

    def test_serve_only_verified_json_under_current_delivery(self):
        raw = b'{"registry":{"example":1},"lean_zip":"omitted"}'
        binding = self.snapshot("delivery", raw)
        path = self.run / "reader-data.json"
        path.write_bytes(raw.replace(b'1', b'2'))
        with self.assertRaisesRegex(ContractError, "reader file changed"):
            readmodel.reader_response(self.run, binding, self.cache)
        self.assertFalse(self.cache)
        path.write_bytes(raw)
        response = readmodel.reader_response(self.run, binding, self.cache)
        self.assertEqual(json.loads(response), dict(binding=binding, data=dict(registry=dict(example=1))))
        self.assertIs(response, readmodel.reader_response(self.run, binding, self.cache))
        self.snapshot("inventory")
        with self.assertRaisesRegex(ContractError, "version changed"):
            readmodel.reader_response(self.run, binding, self.cache)

    def test_status_revalidates_complete_payload_including_same_sequence_changes(self):
        from http.server import BaseHTTPRequestHandler
        from unittest.mock import Mock
        with patch("http.server.ThreadingHTTPServer") as server, patch("mathpaperverifier.assistant.ReaderService"), \
             patch("builtins.print"), patch("mathpaperverifier.presentation.projection") as projection:
            server.return_value.server_port = 0
            serve(self.run, "127.0.0.1", 0)
            handler = server.call_args.args[1]
            self.assertTrue(issubclass(handler, BaseHTTPRequestHandler))

            def get(tag=None):
                req = handler.__new__(handler)
                req.path = "/api/status"
                req.headers = {"If-None-Match": tag} if tag else {}
                req.send_response, req.send_header, req.end_headers = Mock(), Mock(), Mock()
                req.wfile = BytesIO()
                req.do_GET()
                return (req.send_response.call_args.args[0], req.wfile.getvalue(),
                        dict(call.args for call in req.send_header.call_args_list)["ETag"])

            projection.return_value = {"sequence": 5, "executor_alive": True}
            status, payload, tag = get()
            self.assertEqual((status, json.loads(payload)), (200, projection.return_value))
            self.assertEqual(get(tag), (304, b"", tag))
            projection.return_value["executor_alive"] = False
            status, payload, second = get(tag)
            self.assertEqual((status, json.loads(payload)), (200, projection.return_value))
            self.assertNotEqual(second, tag)

    def test_change_between_live_receipt_selection_and_loading(self):
        self.snapshot("inventory")
        self.store.completed.return_value = {}
        with self.assertRaisesRegex(ContractError, "selected receipts"):
            readmodel.selected(self.run)

    def test_mid_request_publication_does_not_poison_cache(self):
        binding = self.snapshot("inventory")
        def update(_):
            self.snapshot("delivery")
            return {"reader_binding": binding}
        with patch.object(readmodel, "reader_data", side_effect=update):
            with self.assertRaisesRegex(ContractError, "snapshot assembly"):
                readmodel.reader_response(self.run, binding, self.cache)
        self.assertFalse(self.cache)

    def test_inner_reader_version_must_match_outer_response(self):
        binding = self.snapshot("inventory")
        with patch.object(readmodel, "reader_data", return_value={"reader_binding": "different"}):
            with self.assertRaisesRegex(ContractError, "reader version"):
                readmodel.reader_response(self.run, binding, self.cache)
        self.assertFalse(self.cache)
