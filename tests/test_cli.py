import io
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from sterling_doc_search.__main__ import (
    DEFAULT_KINDS,
    ModelUnavailableError,
    ProviderConfigurationError,
    SearchResult,
    _http_error_message,
    _system_one_endpoint,
    _validate_local_endpoint,
    _query_expression,
    _rebuild_index,
    _token_variants,
    _wsl_gateway_ip,
    default_index_path,
    index_corpus,
    resolve_model_endpoints,
    resolve_provider_config,
    rerank,
    run_search,
    search,
)
from sterling_doc_search.tui import _open_source, _wrap


class SearchCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.docs = self.root / "docs"
        (self.docs / "api_javadocs").mkdir(parents=True)
        (self.docs / "restdoc" / "groups" / "orders").mkdir(parents=True)
        (self.docs / "propertydocs").mkdir()
        self.db = self.root / "data" / "index.sqlite3"
        (self.docs / "api_javadocs" / "createOrder.html").write_text(
            "<html><head><title>createOrder API</title></head>"
            "<body><h1>createOrder</h1><p>Creates an order using the supplied input document.</p>"
            "<script>ignoredSecret()</script></body></html>",
            encoding="utf-8",
        )
        (self.docs / "restdoc" / "groups" / "orders" / "Order.html").write_text(
            "<html><head><title>Order REST</title></head>"
            "<body><h1>Orders</h1><p>Retrieve order details and status.</p></body></html>",
            encoding="utf-8",
        )
        (self.docs / "propertydocs" / "order.html").write_text(
            "<html><head><title>Order property</title></head>"
            "<body><p>Unindexed property document</p></body></html>",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_index_is_incremental_and_kind_selective(self):
        self.assertEqual(index_corpus(self.db, self.docs, ["api", "rest"]), (2, 0, 0))
        self.assertEqual(index_corpus(self.db, self.docs, ["api", "rest"]), (0, 2, 0))
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (0, 0, 0))

    def _write_property_file(self, properties):
        property_dir = self.docs / "propertydocs" / "files"
        property_dir.mkdir(parents=True, exist_ok=True)
        path = property_dir / "yfs.properties.html"
        rows = "".join(
            f"""
            <TR><TD><a name="{name}"></a><B>{name}</B></TD>
            <TD>Y</TD><TD><DIV>Data Type: {data_type}<BR>Modifiable: Y<BR>
            Modifiable At Runtime: N<BR>Permissible Values: true,false</DIV></TD>
            <TD>{description}</TD></TR>
            """
            for name, data_type, description in properties
        )
        path.write_text(
            "<HTML><TITLE>Properties</TITLE><TABLE>"
            "<TR><TD>File</TD><TD>yfs.properties</TD></TR>"
            "<TR><TD>Name</TD><TD>DB</TD><TD>Attributes</TD><TD>Description</TD></TR>"
            f"{rows}</TABLE></HTML>",
            encoding="utf-8",
        )
        return path

    def test_property_entries_are_chunked_and_natural_language_searchable(self):
        self._write_property_file([
            (
                "agent.bulk.sender.batch.size",
                "Integer",
                "Controls the number of messages sent using a single queue sender.",
            ),
            (
                "agent.bulk.sender.enabled",
                "Boolean",
                "Controls bulk message sending for agents.",
            ),
        ])
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (2, 0, 0))
        exact = search(self.db, "agent.bulk.sender.enabled", ["property"])
        self.assertEqual(exact[0].identifier, "agent.bulk.sender.enabled")
        self.assertTrue(exact[0].exact)
        self.assertEqual(
            exact[0].path,
            "propertydocs/files/yfs.properties.html#agent.bulk.sender.enabled",
        )
        self.assertIn("Database Support: Y", exact[0].body)
        self.assertIn("Data Type: Boolean", exact[0].body)
        self.assertIn("Properties file: yfs.properties", exact[0].body)
        natural = search(self.db, "which property controls bulk message sending", ["property"])
        self.assertEqual(natural[0].identifier, "agent.bulk.sender.enabled")
        dotted_words = search(self.db, "agent bulk sender enabled", ["property"])
        self.assertEqual(dotted_words[0].identifier, "agent.bulk.sender.enabled")
        self.assertTrue(dotted_words[0].exact)

    def test_property_incremental_update_and_delete_removes_chunks(self):
        path = self._write_property_file([
            ("agent.bulk.sender.enabled", "Boolean", "Controls bulk message sending.")
        ])
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (1, 0, 0))
        self._write_property_file([
            ("agent.bulk.sender.enabled", "Boolean", "Updated bulk message setting."),
            ("agent.bulk.sender.batch.size", "Integer", "Sets batch size for sending."),
        ])
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (2, 0, 0))
        updated = search(self.db, "updated bulk message setting", ["property"])
        self.assertEqual(updated[0].identifier, "agent.bulk.sender.enabled")
        path.unlink()
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (0, 0, 2))
        self.assertEqual(search(self.db, "agent.bulk.sender.enabled", ["property"]), [])
        connection = sqlite3.connect(self.db)
        try:
            orphan_count = connection.execute(
                "SELECT COUNT(*) FROM documents_fts WHERE rowid NOT IN (SELECT id FROM documents)"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(orphan_count, 0)

    def test_property_page_without_rows_falls_back_to_one_document(self):
        property_dir = self.docs / "propertydocs" / "files"
        property_dir.mkdir(parents=True)
        (property_dir / "custom.properties.html").write_text(
            "<html><title>Custom settings</title><body>Fallback documentation text.</body></html>",
            encoding="utf-8",
        )
        (self.docs / "propertydocs" / "categories").mkdir()
        (self.docs / "propertydocs" / "categories" / "duplicate.html").write_text(
            "<html>Duplicate property content</html>",
            encoding="utf-8",
        )
        self.assertEqual(index_corpus(self.db, self.docs, ["property"]), (1, 0, 0))
        results = search(self.db, "fallback documentation", ["property"])
        self.assertEqual(results[0].identifier, "custom.properties")
        self.assertEqual(results[0].path, "propertydocs/files/custom.properties.html")
        self.assertEqual(DEFAULT_KINDS, ["api", "rest", "property"])

    def test_source_and_version_get_separate_indexes(self):
        other_docs = self.root / "other-docs"
        other_docs.mkdir()
        self.assertNotEqual(
            default_index_path(self.docs, "10.0.0.1"),
            default_index_path(other_docs, "10.0.0.1"),
        )
        self.assertNotEqual(
            default_index_path(self.docs, "10.0.0.1"),
            default_index_path(self.docs, "10.0.0.2"),
        )
        index_corpus(self.db, self.docs, ["api"], "10.0.0.1")
        with self.assertRaises(ValueError):
            index_corpus(self.db, self.docs, ["api"], "10.0.0.2")
        with self.assertRaises(ValueError):
            index_corpus(self.docs / "inside.sqlite3", self.docs, ["api"])

    def test_deleted_files_are_removed_and_rebuild_clears_index(self):
        index_corpus(self.db, self.docs, ["rest"])
        rest_file = next((self.docs / "restdoc").rglob("*.html"))
        rest_file.unlink()
        self.assertEqual(index_corpus(self.db, self.docs, ["rest"]), (0, 0, 1))
        _rebuild_index(self.db, self.docs)
        self.assertFalse(self.db.exists())
        self.assertEqual(index_corpus(self.db, self.docs, ["rest"]), (0, 0, 0))

    def test_exact_api_search_includes_source_and_clean_snippet(self):
        (self.docs / "api_javadocs" / "createOrderFromQuote.html").write_text(
            "<html><head><title>createOrderFromQuote</title></head>"
            "<body><nav>createOrder navigation</nav><main>Creates a quote order.</main></body></html>",
            encoding="utf-8",
        )
        index_corpus(self.db, self.docs, ["api", "rest"])
        results = search(self.db, "createOrder", ["api", "rest"])
        exact_api = next(result for result in results if result.path.endswith("/createOrder.html"))
        prefixed_api = next(
            result for result in results if result.path.endswith("/createOrderFromQuote.html")
        )
        self.assertEqual(exact_api.kind, "api")
        self.assertTrue(exact_api.exact)
        self.assertFalse(prefixed_api.exact)
        self.assertEqual(results[0].path, "api_javadocs/createOrder.html")
        self.assertEqual(exact_api.identifier, "createOrder")
        self.assertEqual(exact_api.path, "api_javadocs/createOrder.html")
        self.assertIn("Creates an order", exact_api.body)
        self.assertNotIn("ignoredSecret", exact_api.body)
        self.assertNotIn("navigation", prefixed_api.body)

    def test_kind_filter_and_stopword_only_query(self):
        index_corpus(self.db, self.docs, ["api", "rest"])
        self.assertEqual(search(self.db, "order status", ["rest"])[0].kind, "rest")
        self.assertEqual(search(self.db, "and the", ["api", "rest"]), [])
        self.assertEqual(_query_expression("createOrder")[0], '"createOrder"*')
        self.assertIn('"createOrder"*', _query_expression("create an order")[0])
        natural_results = search(self.db, "create an order", ["api", "rest"])
        self.assertEqual(natural_results[0].identifier, "createOrder")
        self.assertTrue(natural_results[0].identifier_match)
        created_results = search(self.db, "which API creates an order", ["api", "rest"])
        self.assertEqual(created_results[0].identifier, "createOrder")
        self.assertEqual(_token_variants("creates"), ["creates", "create", "creat"])
        self.assertEqual(_token_variants("orders"), ["orders", "order"])
        self.assertEqual(_query_expression("createOrder")[0], '"createOrder"*')

    def test_system_one_choice_request_maps_probabilities_to_candidates(self):
        candidates = [
            SearchResult(7, "api", "api/createOrder.html", "createOrder", "createOrder",
                         "Creates an order.", -1.0, True),
            SearchResult(8, "rest", "rest/order.html", "Order", "Order",
                         "Lists order details.", -0.5, False),
        ]

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({
                    "model": "tev1:4b",
                    "answers": {
                        "best_candidate": {
                            "type": "choice",
                            "choice": "c1",
                            "probabilities": {"c1": 0.91, "c2": 0.09},
                            "confidence": 0.88,
                        }
                    },
                    "usage": {"input_tokens": 122, "output_tokens": 2},
                }).encode()

        class FakeOpener:
            request = None

            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return FakeResponse()

        fake_opener = FakeOpener()
        with patch(
            "sterling_doc_search.__main__.resolve_model_endpoints",
            return_value=["http://127.0.0.1:11434/v1/systemone"],
        ):
            with patch("urllib.request.build_opener", return_value=fake_opener):
                ranked, metadata = rerank(
                    candidates,
                    "where is createOrder documented?",
                    "http://127.0.0.1:11434",
                    "tev1:4b",
                )
        request = fake_opener.request
        body = json.loads(request.data)
        self.assertLess(len(request.data), 60 * 1024)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/v1/systemone")
        self.assertEqual(body["model"], "tev1:4b")
        self.assertEqual(set(body["questions"]["best_candidate"]["criteria"]), {"c1", "c2"})
        self.assertEqual(body["questions"]["best_candidate"]["type"], "choice")
        self.assertEqual(
            {candidate["key"] for candidate in body["state"]["candidates"]},
            {"c1", "c2"},
        )
        self.assertEqual(len(request.data), len(json.dumps(body).encode()))
        self.assertEqual(ranked[0].row_id, 7)
        self.assertEqual(ranked[0].relevance, 0.91)
        self.assertEqual(metadata.selected_identifier, "createOrder")
        self.assertEqual(metadata.confidence, 0.88)
        self.assertEqual(metadata.model, "tev1:4b")
        self.assertEqual(metadata.response["usage"]["input_tokens"], 122)

    def test_system_one_invalid_response_is_rejected(self):
        candidates = [
            SearchResult(7, "api", "a.html", "createOrder", "createOrder", "a", -1.0, True),
            SearchResult(8, "rest", "b.html", "Order", "Order", "b", -0.5, False),
        ]

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({
                    "model": "tev1:4b",
                    "answers": {
                        "best_candidate": {
                            "type": "choice",
                            "choice": "invented",
                            "probabilities": {"invented": 1.0},
                            "confidence": 1.0,
                        }
                    },
                }).encode()

        class FakeOpener:
            def open(self, request, timeout):
                return FakeResponse()

        with patch(
            "sterling_doc_search.__main__.resolve_model_endpoints",
            return_value=["http://127.0.0.1:11434/v1/systemone"],
        ):
            with patch("urllib.request.build_opener", return_value=FakeOpener()):
                with self.assertRaisesRegex(ValueError, "unknown candidate key"):
                    rerank(candidates, "query", "http://127.0.0.1:11434", "tev1:4b")

    def test_endpoint_resolution_and_remote_endpoint_rejection(self):
        with patch("sterling_doc_search.__main__._wsl_gateway_ip", return_value="172.27.112.1"):
            with patch.dict("os.environ", {"OLLAMA_HOST": "172.27.112.1:11434"}, clear=True):
                endpoints = resolve_model_endpoints()
        self.assertEqual(
            endpoints,
            [
                "http://172.27.112.1:11434/v1/systemone",
                "http://127.0.0.1:11434/v1/systemone",
            ],
        )
        self.assertEqual(
            _validate_local_endpoint("http://172.27.112.1:11434", "172.27.112.1"),
            "http://172.27.112.1:11434/v1/systemone",
        )
        with self.assertRaises(ValueError):
            _validate_local_endpoint("https://example.com/v1/systemone", "172.27.112.1")
        with self.assertRaises(ValueError):
            _validate_local_endpoint("http://192.168.1.88:11434", "172.27.112.1")
        with patch("sterling_doc_search.__main__._is_wsl", return_value=False):
            with patch("sterling_doc_search.__main__.subprocess.run") as run:
                self.assertIsNone(_wsl_gateway_ip())
                run.assert_not_called()

    def test_sarvam_uses_system_one_endpoint_model_and_header(self):
        candidates = [
            SearchResult(7, "api", "api/createOrder.html", "createOrder", "createOrder",
                         "Creates an order.", -1.0, True),
            SearchResult(8, "rest", "rest/order.html", "Order", "Order",
                         "Lists order details.", -0.5, False),
        ]

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps({
                    "model": "sarvam-prism",
                    "answers": {
                        "best_candidate": {
                            "type": "choice",
                            "choice": "c1",
                            "probabilities": {"c1": 0.8, "c2": 0.2},
                            "confidence": 0.8,
                        }
                    },
                }).encode()

        with patch.dict(os.environ, {"SARVAM_API_KEY": "secret-value"}, clear=True):
            with patch(
                "urllib.request.urlopen", return_value=FakeResponse()
            ) as urlopen:
                rerank(
                    candidates,
                    "which API creates an order?",
                    "https://api.sarvam.ai/v2",
                    None,
                    provider="sarvam",
                )
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.sarvam.ai/v2/systemone")
        self.assertEqual(
            {key.lower(): value for key, value in request.header_items()}[
                "api-subscription-key"
            ],
            "secret-value",
        )
        body = json.loads(request.data)
        self.assertEqual(body["model"], "sarvam-prism")
        self.assertEqual(body["questions"]["best_candidate"]["type"], "choice")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 60.0)

    def test_remote_endpoint_rules_and_bearer_auth(self):
        self.assertEqual(
            _system_one_endpoint("https://rank.example/v2", "remote"),
            "https://rank.example/v2/systemone",
        )
        self.assertEqual(
            _system_one_endpoint(
                "https://rank.example/v2/systemone", "remote"
            ),
            "https://rank.example/v2/systemone",
        )
        with self.assertRaisesRegex(ValueError, "Refusing non-local endpoint"):
            _system_one_endpoint("http://192.0.2.4/v1/systemone", "remote")
        with patch("sterling_doc_search.__main__._wsl_gateway_ip", return_value="172.27.112.1"):
            self.assertEqual(
                _system_one_endpoint("http://172.27.112.1:8000", "remote"),
                "http://172.27.112.1:8000/v1/systemone",
            )
        with patch.dict(os.environ, {"STERLING_MODEL_API_KEY": "remote-secret"}, clear=True):
            endpoints, model, headers, timeout = resolve_provider_config(
                "remote", "https://rank.example/v2", "test-model", None
            )
        self.assertEqual(endpoints, ["https://rank.example/v2/systemone"])
        self.assertEqual(model, "test-model")
        self.assertEqual(headers, {"Authorization": "Bearer remote-secret"})
        self.assertEqual(timeout, 60.0)

    def test_sarvam_endpoint_without_scheme_defaults_to_https(self):
        self.assertEqual(
            _system_one_endpoint("api.sarvam.ai/v2", "sarvam"),
            "https://api.sarvam.ai/v2/systemone",
        )
        with self.assertRaisesRegex(ValueError, "must use HTTPS"):
            _system_one_endpoint("http://api.sarvam.ai/v2", "sarvam")

    def test_nested_cloud_http_error_shape_is_parsed_and_redacted(self):
        error = urllib.error.HTTPError(
            "https://api.sarvam.ai/v2/systemone",
            503,
            "Service Unavailable",
            {},
            io.BytesIO(json.dumps({
                "error": {
                    "message": "Rejected secret-456",
                    "code": "service_busy",
                    "request_id": "nested-req-9",
                }
            }).encode()),
        )
        message = _http_error_message(error, "secret-456")
        self.assertIn("HTTP 503", message)
        self.assertIn("service_busy", message)
        self.assertIn("nested-req-9", message)
        self.assertNotIn("secret-456", message)

    def test_missing_sarvam_key_falls_back_without_network(self):
        index_corpus(self.db, self.docs, ["api", "rest"])
        with patch.dict(os.environ, {}, clear=True):
            with patch("urllib.request.urlopen") as urlopen:
                outcome = run_search(
                    self.db, "order", ["api", "rest"], 5, True, None, None,
                    provider="sarvam",
                )
        self.assertIn("SARVAM_API_KEY", outcome.warning)
        self.assertIsNone(outcome.ranking)
        self.assertTrue(outcome.results)
        urlopen.assert_not_called()

    def test_cloud_http_errors_are_concise_and_redact_key(self):
        candidates = [
            SearchResult(7, "api", "api/createOrder.html", "createOrder", "createOrder",
                         "Creates an order.", -1.0, True),
            SearchResult(8, "rest", "rest/order.html", "Order", "Order",
                         "Lists order details.", -0.5, False),
        ]
        body = json.dumps({
            "message": "Rejected secret-123",
            "code": "invalid_key",
            "request_id": "req-42",
        }).encode()
        error = urllib.error.HTTPError(
            "https://api.sarvam.ai/v2/systemone",
            429,
            "Too Many Requests",
            {},
            io.BytesIO(body),
        )
        with patch.dict(os.environ, {"SARVAM_API_KEY": "secret-123"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=error):
                with self.assertRaises(ModelUnavailableError) as raised:
                    rerank(
                        candidates,
                        "order",
                        None,
                        None,
                        provider="sarvam",
                    )
        self.assertIn("HTTP 429", str(raised.exception))
        self.assertIn("req-42", str(raised.exception))
        self.assertNotIn("secret-123", str(raised.exception))

    def test_remote_provider_requires_model_and_endpoint(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ProviderConfigurationError, "STERLING_MODEL"):
                resolve_provider_config("remote", None, None, None)
            with self.assertRaisesRegex(ProviderConfigurationError, "STERLING_MODEL_ENDPOINT"):
                resolve_provider_config("remote", None, "test-model", None)

    def test_search_helper_falls_back_lexically_and_tui_wraps(self):
        index_corpus(self.db, self.docs, ["api", "rest"])
        with patch(
            "sterling_doc_search.__main__.rerank",
            side_effect=ModelUnavailableError("connection refused"),
        ):
            outcome = run_search(
                self.db, "order", ["api", "rest"], 5, True, None, "tev1:4b"
            )
        self.assertIn("connection refused", outcome.warning)
        self.assertTrue(outcome.results)
        self.assertEqual(_wrap("one two three", 7), ["one two", "three"])

    def test_open_source_preserves_and_opens_property_anchor(self):
        source_dir = self.docs / "propertydocs" / "files"
        source_dir.mkdir(parents=True)
        (source_dir / "yfs.properties.html").write_text("<html></html>", encoding="utf-8")
        with patch("sterling_doc_search.tui.subprocess.run") as run:
            _open_source(
                self.docs,
                "propertydocs/files/yfs.properties.html#agent.bulk.sender.enabled",
            )
        command = run.call_args.args[0]
        self.assertEqual(command[0], "wslview")
        self.assertTrue(command[1].endswith("#agent.bulk.sender.enabled"))

    def test_lexical_mode_does_not_invoke_model(self):
        index_corpus(self.db, self.docs, ["api", "rest"])
        with patch("sterling_doc_search.__main__.rerank") as rerank_mock:
            outcome = run_search(
                self.db, "createOrder", ["api", "rest"], 5, False, None, "tev1:4b"
            )
        rerank_mock.assert_not_called()
        self.assertIsNone(outcome.ranking)


if __name__ == "__main__":
    unittest.main()
