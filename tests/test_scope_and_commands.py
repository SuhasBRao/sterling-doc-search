import unittest
import tempfile
import sqlite3
import os
from pathlib import Path
from unittest.mock import patch

from sterling_doc_search.__main__ import (
    DEFAULT_KINDS,
    KINDS,
    NAV_API_PATHS,
    SCOPE_METADATA_VERSION,
    _connect,
    _search_detailed,
    classify_api_path,
    classify_document_path,
    identifier_match_quality,
    identifier_matches,
    identifier_tokens,
    index_corpus,
    infer_query_intent,
    infer_scope_intent,
    is_exact_identifier,
    search,
    strip_scope_cues,
)
from sterling_doc_search.tui import (
    SLASH_COMMANDS,
    SlashState,
    apply_slash_command,
    complete_slash_command,
    default_provider_check,
    format_slash_help,
    parse_slash_command,
    slash_suggestions,
)


def write_html(root: Path, relative: str, title: str, body: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"<html><head><title>{title}</title></head><body><h1>{title}</h1>"
        f"<p>{body}</p></body></html>",
        encoding="utf-8",
    )
    return path


class ScopeClassificationTests(unittest.TestCase):
    def test_classify_api_paths(self):
        self.assertEqual(
            classify_api_path("api_javadocs/com/yantra/api/omp/order/createOrder.html"),
            ("com.yantra.api.omp.order", "oob"),
        )
        self.assertEqual(
            classify_api_path(
                "api_javadocs/com/yantra/pca/ycd/japi/ue/YCDCheckOrderPriceMatchUE.html"
            ),
            ("com.yantra.pca.ycd.japi.ue", "ue"),
        )
        self.assertEqual(
            classify_api_path(
                "api_javadocs/XSD/HTML/YFS_determineChainedOrderForConsolidationUE_output.html"
            ),
            ("XSD", "schema"),
        )
        self.assertEqual(
            classify_api_path("api_javadocs/JSON/YFS_createOrder_output.json"),
            ("JSON", "schema"),
        )
        self.assertEqual(
            classify_api_path("api_javadocs/XML/YFS_createOrder_output.xml"),
            ("XML", "schema"),
        )
        self.assertEqual(
            classify_api_path("api_javadocs/com/yantra/common/CommonHelper.html"),
            ("com.yantra.common", "other"),
        )
        for nav_path in NAV_API_PATHS:
            self.assertEqual(classify_api_path(nav_path), ("", "nav"))
        self.assertEqual(
            classify_document_path("property", "propertydocs/files/yfs.properties.html#x"),
            ("", ""),
        )
        self.assertEqual(
            classify_document_path(
                "api", "api_javadocs/com/yantra/api/omp/order/createOrder.html"
            ),
            ("com.yantra.api.omp.order", "oob"),
        )


class IntentAndIdentifierTests(unittest.TestCase):
    def test_scope_intent_cues_and_property_precedence(self):
        for query in (
            "which user exit validates order",
            "find UEs for promotions",
            "japi.ue customization hook",
            "extension point override",
        ):
            self.assertEqual(infer_scope_intent(query), "ue", query)
        for query in (
            "XSD for order",
            "order message schema",
            "json payload",
            "xml request/response template",
        ):
            self.assertEqual(infer_scope_intent(query), "schema", query)
        for query in (
            "which API creates an order",
            "out of box method",
            "java interface service operation",
        ):
            self.assertEqual(infer_scope_intent(query), "oob", query)
        self.assertEqual(infer_scope_intent("send message API"), "oob")
        self.assertEqual(infer_scope_intent("order message"), "schema")
        self.assertEqual(infer_scope_intent("order message schema"), "schema")
        self.assertIsNone(infer_scope_intent("order status update"))
        self.assertIsNone(infer_scope_intent("YFSValidateExternalPromotionsUE"))
        self.assertEqual(
            infer_query_intent("which property controls bulk message sending"),
            (None, "property"),
        )
        for query in (
            "bulk message sending setting",
            "bulk message sending settings",
            "bulk message sending tunable",
            "bulk message sending controlled by",
        ):
            self.assertEqual(infer_query_intent(query), (None, "property"), query)
        self.assertEqual(
            infer_query_intent("REST endpoint for order"), (None, "rest")
        )
        self.assertEqual(infer_query_intent("order swagger docs"), (None, "rest"))
        self.assertIsNone(infer_scope_intent("REST endpoint for order"))
        self.assertEqual(strip_scope_cues("which user exit validates order"), "which validates order")
        self.assertEqual(strip_scope_cues("REST endpoint for order"), "for order")

    def test_camel_case_order_insensitive_identifier_matching(self):
        self.assertEqual(
            identifier_tokens("changeOrderStatus"), ["change", "order", "status"]
        )
        self.assertEqual(
            identifier_tokens("YFSValidateExternalPromotionsUE"),
            ["yfs", "validate", "external", "promotions", "ue"],
        )
        self.assertTrue(identifier_matches("order status update", "changeOrderStatus"))
        self.assertTrue(identifier_matches("order status update", "updateOrderStatus"))
        self.assertTrue(identifier_matches("status order", "changeOrderStatus"))
        self.assertFalse(identifier_matches("order shipment", "changeOrderStatus"))
        self.assertTrue(
            is_exact_identifier(
                "YFSValidateExternalPromotionsUE", "YFSValidateExternalPromotionsUE"
            )
        )
        self.assertFalse(
            is_exact_identifier(
                "YFSValidateExternalPromotionsUE_output",
                "YFSValidateExternalPromotionsUE",
            )
        )
        self.assertEqual(identifier_match_quality("create order", "createOrder"), 0)
        self.assertEqual(
            identifier_match_quality("create order", "createOrderFromQuote"), 1
        )
        self.assertEqual(
            identifier_match_quality(
                "controls bulk sending", "YFS_OPPORTUNITY.personalinfoattributes"
            ),
            1,
        )


class ScopeSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.docs = root / "docs"
        cls.db = root / "index.sqlite3"
        oob = "api_javadocs/com/yantra/api/omp/order"
        write_html(
            cls.docs,
            f"{oob}/createOrder.html",
            "createOrder API",
            "createOrder creates an order using the supplied input document.",
        )
        write_html(
            cls.docs,
            f"{oob}/createOrderFromQuote.html",
            "createOrderFromQuote API",
            "createOrderFromQuote creates an order from a quote.",
        )
        write_html(
            cls.docs,
            f"{oob}/changeOrderStatus.html",
            "changeOrderStatus API",
            "changeOrderStatus updates the status of an order.",
        )
        write_html(
            cls.docs,
            f"{oob}/updateOrderStatus.html",
            "updateOrderStatus API",
            "updateOrderStatus updates order status details.",
        )
        write_html(
            cls.docs,
            f"{oob}/fallbackOob.html",
            "fallbackOob API",
            "zzzuniqueterm creates an order fallback documentation.",
        )
        write_html(
            cls.docs,
            f"{oob}/sendMessage.html",
            "sendMessage API",
            "sendMessage sends a message through the order API.",
        )
        write_html(
            cls.docs,
            f"{oob}/weakBatchOob.html",
            "weakBatchOob API",
            "batch helper creates an order fallback documentation.",
        )
        ue = "api_javadocs/com/yantra/yfs/japi/ue"
        write_html(
            cls.docs,
            f"{ue}/YFSValidateExternalPromotionsUE.html",
            "YFSValidateExternalPromotionsUE",
            "YFSValidateExternalPromotionsUE validates external promotions for an order.",
        )
        write_html(
            cls.docs,
            f"{ue}/YCDCheckOrderPriceMatchUE.html",
            "YCDCheckOrderPriceMatchUE",
            "YCDCheckOrderPriceMatchUE checks order price match.",
        )
        write_html(
            cls.docs,
            f"{ue}/YFSVerifyOrderUE.html",
            "YFSVerifyOrderUE",
            "YFSVerifyOrderUE validates and verifies an order.",
        )
        write_html(
            cls.docs,
            "api_javadocs/XSD/HTML/YFS_ORDER_CHANGE.ON_ORDER_RELEASE_STATUS_CHANGE.html",
            "Order status update schema",
            "Order status update message schema payload for order status changes.",
        )
        write_html(
            cls.docs,
            "api_javadocs/XSD/HTML/YFSExactSchemaIdentifier.html",
            "YFSExactSchemaIdentifier schema",
            "Schema document with uniqueSchemaTerm for order.",
        )
        for index in range(60):
            write_html(
                cls.docs,
                f"api_javadocs/XSD/HTML/YFS_ORDER_STATUS_UPDATE_SCHEMA_{index}.html",
                f"Order status update schema {index}",
                "order status update order status update schema payload message "
                "order status update order status update",
            )
        write_html(
            cls.docs,
            "api_javadocs/JSON/order_message.json",
            "order_message",
            '{"message": "order message schema json payload"}',
        )
        write_html(
            cls.docs,
            "api_javadocs/XML/order_message.xml",
            "order_message",
            "<order><message>order message schema xml payload</message></order>",
        )
        write_html(
            cls.docs,
            "api_javadocs/com/yantra/common/CommonHelper.html",
            "CommonHelper",
            "Common helper for order status operations.",
        )
        write_html(
            cls.docs,
            "restdoc/groups/order/index.html",
            "Order REST Resource Group",
            "Order REST resource group. GET /order retrieves order details through the REST endpoint.",
        )
        write_html(
            cls.docs,
            "restdoc/groups/order/com.ibm.sterling.order.Order.html",
            "Order REST Resource",
            "Order REST endpoint for order lookup and maintenance.",
        )
        write_html(
            cls.docs,
            "restdoc/groups/queue/com.ibm.sterling.queue.Dispatch.html",
            "Queue Dispatch REST Resource",
            "batch dispatch agents queue documentation for REST clients.",
        )
        write_html(
            cls.docs,
            "api_javadocs/allclasses-index.html",
            "All Classes",
            "createOrder nav page uniqueNavTerm",
        )
        write_html(
            cls.docs,
            "api_javadocs/index.html",
            "Index",
            "nav index page uniqueNavTerm",
        )
        property_path = cls.docs / "propertydocs" / "files" / "yfs.properties.html"
        property_path.parent.mkdir(parents=True, exist_ok=True)
        rows = "".join(
            f"""
            <TR><TD><a name="{name}"></a><B>{name}</B></TD>
            <TD>Y</TD><TD><DIV>Data Type: {data_type}<BR>Modifiable: Y<BR>
            Modifiable At Runtime: N<BR>Permissible Values: true,false</DIV></TD>
            <TD>{description}</TD></TR>
            """
            for name, data_type, description in (
                (
                    "agent.bulk.sender.batch.size",
                    "Integer",
                    "Controls the number of messages sent in a batch.",
                ),
                (
                    "agent.bulk.sender.enabled",
                    "Boolean",
                    "Controls bulk message sending for agents.",
                ),
                (
                    "agent.bulk.sender.dispatch",
                    "Integer",
                    "Controls batch dispatch agents queue size.",
                ),
                (
                    "YFS_OPPORTUNITY.personalinfoattributes",
                    "String",
                    "This property controls deletion and restriction of XML names.",
                ),
            )
        )
        property_path.write_text(
            "<HTML><TITLE>Properties</TITLE><TABLE>"
            "<TR><TD>File</TD><TD>yfs.properties</TD></TR>"
            "<TR><TD>Name</TD><TD>DB</TD><TD>Attributes</TD><TD>Description</TD></TR>"
            f"{rows}</TABLE></HTML>",
            encoding="utf-8",
        )
        index_corpus(cls.db, cls.docs, ["api", "rest", "property"])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_index_populates_scope_metadata_and_skips_navigation(self):
        connection = sqlite3.connect(self.db)
        try:
            rows = {
                path: (package, api_scope)
                for path, package, api_scope in connection.execute(
                    "SELECT path, package, api_scope FROM documents WHERE kind = 'api'"
                )
            }
        finally:
            connection.close()
        self.assertNotIn("api_javadocs/allclasses-index.html", rows)
        self.assertNotIn("api_javadocs/index.html", rows)
        self.assertEqual(
            rows["api_javadocs/com/yantra/api/omp/order/createOrder.html"],
            ("com.yantra.api.omp.order", "oob"),
        )
        self.assertEqual(
            rows["api_javadocs/com/yantra/yfs/japi/ue/YFSVerifyOrderUE.html"],
            ("com.yantra.yfs.japi.ue", "ue"),
        )
        self.assertEqual(
            rows["api_javadocs/XSD/HTML/YFSExactSchemaIdentifier.html"],
            ("XSD", "schema"),
        )
        self.assertEqual(
            rows["api_javadocs/JSON/order_message.json"], ("JSON", "schema")
        )
        self.assertEqual(
            rows["api_javadocs/com/yantra/common/CommonHelper.html"],
            ("com.yantra.common", "other"),
        )
        nav_results = search(self.db, "uniqueNavTerm", ["api"])
        self.assertEqual(nav_results, [])

    def test_auto_ranking_required_queries(self):
        results = search(self.db, "which API creates an order", ["api"], limit=5)
        self.assertEqual(results[0].identifier, "createOrder")
        self.assertEqual(results[0].api_scope, "oob")
        self.assertEqual(results[0].package, "com.yantra.api.omp.order")

        results = search(self.db, "which user exit validates order", ["api"], limit=5)
        self.assertEqual(results[0].api_scope, "ue")
        self.assertEqual(results[0].kind, "api")

        results = search(self.db, "order status update", ["api"], limit=5)
        self.assertEqual(
            {result.identifier for result in results[:2]},
            {"changeOrderStatus", "updateOrderStatus"},
        )
        self.assertTrue(all(result.api_scope == "oob" for result in results[:2]))

        results = search(self.db, "XSD for order", ["api"], limit=5)
        self.assertEqual(results[0].api_scope, "schema")

        results = search(self.db, "order message schema", ["api"], limit=5)
        self.assertEqual(results[0].api_scope, "schema")

        results = search(
            self.db,
            "which property controls bulk message sending",
            ["api", "rest", "property"],
            limit=5,
        )
        self.assertEqual(results[0].kind, "property")
        self.assertEqual(results[0].identifier, "agent.bulk.sender.enabled")

        results = search(
            self.db, "YFSValidateExternalPromotionsUE", ["api"], limit=5
        )
        self.assertEqual(results[0].identifier, "YFSValidateExternalPromotionsUE")
        self.assertTrue(results[0].exact)
        self.assertEqual(results[0].api_scope, "ue")

        results = search(self.db, "YFSExactSchemaIdentifier", ["api"], limit=5)
        self.assertEqual(results[0].identifier, "YFSExactSchemaIdentifier")
        self.assertTrue(results[0].exact)
        self.assertEqual(results[0].api_scope, "schema")

    def test_property_setting_intent_beats_soft_schema_cues(self):
        results = search(
            self.db,
            "bulk message sending setting",
            ["api", "rest", "property"],
            limit=5,
        )
        self.assertEqual(results[0].kind, "property")
        self.assertEqual(results[0].identifier, "agent.bulk.sender.enabled")

        results, warning, scope_used, effective_kinds = _search_detailed(
            self.db, "send message API", ["api"], limit=5, scope="auto"
        )
        self.assertIsNone(warning)
        self.assertEqual(scope_used, "oob")
        self.assertEqual(effective_kinds, ["api"])
        self.assertTrue(results)
        self.assertEqual(results[0].identifier, "sendMessage")
        self.assertEqual(results[0].api_scope, "oob")

        results, warning, scope_used, _ = _search_detailed(
            self.db, "order message", ["api"], limit=5, scope="auto"
        )
        self.assertIsNone(warning)
        self.assertEqual(scope_used, "schema")
        self.assertTrue(results)
        self.assertTrue(all(result.api_scope == "schema" for result in results))

    def test_rest_intent_narrows_default_kinds_and_strips_cues(self):
        results, warning, scope_used, effective_kinds = _search_detailed(
            self.db,
            "REST endpoint for order",
            ["api", "rest", "property"],
            limit=5,
            scope="auto",
        )
        self.assertIsNone(warning)
        self.assertEqual(scope_used, "auto")
        self.assertEqual(effective_kinds, ["rest"])
        self.assertTrue(results)
        self.assertEqual(results[0].kind, "rest")

        _, _, _, explicit_effective = _search_detailed(
            self.db,
            "REST endpoint for order",
            ["api", "rest", "property"],
            limit=5,
            scope="auto",
            explicit_kinds=True,
        )
        self.assertEqual(explicit_effective, ["api", "rest", "property"])

    def test_auto_ranking_does_not_bury_non_api_kinds_behind_oob(self):
        results = search(
            self.db,
            "batch dispatch agents",
            ["api", "rest", "property"],
            limit=10,
        )
        positions = {result.kind: [] for result in results}
        for index, result in enumerate(results):
            positions[result.kind].append(index)
        self.assertTrue(positions["property"])
        self.assertTrue(positions["rest"])
        self.assertTrue(positions["api"])
        first_api = min(positions["api"])
        self.assertLess(min(positions["property"]), first_api)
        self.assertLess(min(positions["rest"]), first_api)
        self.assertNotEqual(results[0].kind, "api")

    def test_explicit_scope_filters_before_candidate_limit_and_schema_cannot_crowd_out(self):
        oob_results = search(
            self.db,
            "order status update",
            ["api"],
            limit=1,
            candidate_limit=1,
            scope="oob",
        )
        self.assertEqual(len(oob_results), 1)
        self.assertEqual(oob_results[0].api_scope, "oob")
        self.assertIn(
            oob_results[0].identifier, {"changeOrderStatus", "updateOrderStatus"}
        )

        schema_results = search(
            self.db,
            "order status update",
            ["api"],
            limit=3,
            candidate_limit=1,
            scope="schema",
        )
        self.assertTrue(schema_results)
        self.assertTrue(all(result.api_scope == "schema" for result in schema_results))

        auto_results = search(
            self.db,
            "order status update",
            ["api"],
            limit=3,
            candidate_limit=1,
        )
        self.assertEqual(auto_results[0].api_scope, "oob")
        self.assertIn(
            auto_results[0].identifier, {"changeOrderStatus", "updateOrderStatus"}
        )

        auto_pair = search(self.db, "order status", ["api"], limit=3)
        self.assertEqual(auto_pair[0].api_scope, "oob")
        all_results, warning, scope_used, _ = _search_detailed(
            self.db, "order status", ["api"], limit=5, candidate_limit=100, scope="all"
        )
        self.assertIsNone(warning)
        self.assertEqual(scope_used, "all")
        self.assertEqual(all_results[0].api_scope, "schema")
        self.assertTrue(any(result.api_scope == "schema" for result in all_results))

    def test_scope_fallback_returns_broader_results_with_warning(self):
        results, warning, scope_used, _ = _search_detailed(
            self.db, "uniqueSchemaTerm", ["api"], scope="oob"
        )
        self.assertTrue(results)
        self.assertEqual(results[0].api_scope, "schema")
        self.assertIsNotNone(warning)
        self.assertIn("scope 'oob'", warning)
        self.assertIn("broader", warning)
        self.assertEqual(scope_used, "all")

        results, warning, scope_used, _ = _search_detailed(
            self.db, "user exit zzzuniqueterm", ["api"], scope="auto"
        )
        self.assertTrue(results)
        self.assertEqual(results[0].identifier, "fallbackOob")
        self.assertEqual(results[0].api_scope, "oob")
        self.assertIsNotNone(warning)
        self.assertIn("inferred scope 'ue'", warning)
        self.assertEqual(scope_used, "auto")


class OldDatabaseMigrationTests(unittest.TestCase):
    def test_old_database_auto_migrates_without_rebuild(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "old.sqlite3"
            connection = sqlite3.connect(db)
            connection.execute(
                """
                CREATE TABLE documents (
                    id INTEGER PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    identifier TEXT NOT NULL,
                    body TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    size INTEGER NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE VIRTUAL TABLE documents_fts USING fts5(
                    title, identifier, body, tokenize = 'unicode61'
                )
                """
            )
            connection.execute(
                "CREATE TABLE index_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            rows = [
                (
                    1,
                    "api_javadocs/com/yantra/api/omp/order/createOrder.html",
                    "api",
                    "createOrder",
                    "createOrder",
                    "createOrder creates an order.",
                    1,
                    1,
                ),
                (
                    2,
                    "api_javadocs/com/yantra/yfs/japi/ue/YFSValidateExternalPromotionsUE.html",
                    "api",
                    "YFSValidateExternalPromotionsUE",
                    "YFSValidateExternalPromotionsUE",
                    "YFSValidateExternalPromotionsUE validates promotions.",
                    1,
                    1,
                ),
                (
                    3,
                    "api_javadocs/XSD/HTML/YFS_determineChainedOrderForConsolidationUE_output.html",
                    "api",
                    "determine chained order",
                    "YFS_determineChainedOrderForConsolidationUE_output",
                    "order schema output",
                    1,
                    1,
                ),
                (
                    4,
                    "api_javadocs/com/yantra/common/CommonHelper.html",
                    "api",
                    "CommonHelper",
                    "CommonHelper",
                    "common helper",
                    1,
                    1,
                ),
                (
                    5,
                    "api_javadocs/allclasses-index.html",
                    "api",
                    "All Classes",
                    "allclasses-index",
                    "allclasses nav",
                    1,
                    1,
                ),
            ]
            connection.executemany(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
            )
            connection.executemany(
                "INSERT INTO documents_fts (rowid, title, identifier, body) VALUES (?, ?, ?, ?)",
                [(row[0], row[3], row[4], row[5]) for row in rows],
            )
            old_fts_sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'documents_fts'"
            ).fetchone()[0]
            connection.commit()
            connection.close()

            results = search(db, "createOrder", ["api"])
            self.assertTrue(results)
            self.assertEqual(results[0].identifier, "createOrder")
            self.assertEqual(results[0].api_scope, "oob")
            self.assertEqual(results[0].package, "com.yantra.api.omp.order")

            connection = sqlite3.connect(db)
            try:
                columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(documents)")
                }
                self.assertIn("package", columns)
                self.assertIn("api_scope", columns)
                metadata = dict(
                    connection.execute("SELECT key, value FROM index_metadata")
                )
                self.assertEqual(
                    metadata.get("scope_metadata_version"), SCOPE_METADATA_VERSION
                )
                stored = dict(
                    connection.execute("SELECT path, api_scope FROM documents")
                )
                self.assertNotIn("api_javadocs/allclasses-index.html", stored)
                self.assertEqual(
                    stored[
                        "api_javadocs/com/yantra/yfs/japi/ue/YFSValidateExternalPromotionsUE.html"
                    ],
                    "ue",
                )
                self.assertEqual(
                    stored[
                        "api_javadocs/XSD/HTML/YFS_determineChainedOrderForConsolidationUE_output.html"
                    ],
                    "schema",
                )
                self.assertEqual(
                    stored["api_javadocs/com/yantra/common/CommonHelper.html"],
                    "other",
                )
                nav_fts_count = connection.execute(
                    "SELECT COUNT(*) FROM documents_fts WHERE rowid = 5"
                ).fetchone()[0]
                self.assertEqual(nav_fts_count, 0)
                new_fts_sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE name = 'documents_fts'"
                ).fetchone()[0]
                self.assertEqual(new_fts_sql, old_fts_sql)
                fts_columns = [
                    row[1] for row in connection.execute("PRAGMA table_info(documents_fts)")
                ]
                self.assertNotIn("package", fts_columns)
                self.assertNotIn("api_scope", fts_columns)
            finally:
                connection.close()

            self.assertEqual(search(db, "allclasses", ["api"]), [])


class SlashCommandTests(unittest.TestCase):
    def test_parse_all_commands_and_errors(self):
        parsed = parse_slash_command("/api create order")
        self.assertTrue(parsed.valid)
        self.assertEqual(parsed.name, "/api")
        self.assertEqual(parsed.query, "create order")
        self.assertEqual(parse_slash_command("/ue YFSVerifyOrderUE").query, "YFSVerifyOrderUE")
        self.assertEqual(parse_slash_command("/schema order").query, "order")
        self.assertEqual(parse_slash_command("/property bulk").query, "bulk")
        self.assertEqual(parse_slash_command("/rest order").query, "order")
        self.assertEqual(parse_slash_command("/all order").query, "order")
        self.assertEqual(parse_slash_command("/scope oob").argument, "oob")
        self.assertEqual(parse_slash_command("/ai on").argument, "on")
        self.assertEqual(parse_slash_command("/ai").argument, "toggle")
        self.assertEqual(parse_slash_command("/provider sarvam").argument, "sarvam")
        self.assertEqual(parse_slash_command("/limit 12").argument, "12")
        for command in ("/help", "/clear", "/quit"):
            self.assertTrue(parse_slash_command(command).valid)

        for bad in (
            "api order",
            "/unknown",
            "/api",
            "/scope bogus",
            "/ai maybe",
            "/provider other",
            "/limit 0",
            "/limit abc",
            "/help extra",
        ):
            self.assertFalse(parse_slash_command(bad).valid, bad)

    def test_suggestions_and_completion(self):
        suggestions = slash_suggestions("/")
        self.assertEqual(
            [suggestion.command for suggestion in suggestions],
            [spec.name for spec in SLASH_COMMANDS],
        )
        self.assertTrue(all(suggestion.description for suggestion in suggestions))
        self.assertEqual(
            [suggestion.command for suggestion in slash_suggestions("/sc")],
            ["/schema", "/scope"],
        )
        self.assertEqual(complete_slash_command("/sc", 0), "/schema ")
        self.assertEqual(complete_slash_command("/sc", 1), "/scope ")
        self.assertEqual(complete_slash_command("/scope o"), "/scope oob")
        self.assertEqual(complete_slash_command("/provider r"), "/provider remote")
        self.assertEqual(
            [suggestion.completion for suggestion in slash_suggestions("/ai ")],
            ["/ai on", "/ai off"],
        )
        self.assertEqual(complete_slash_command("/ai ", 0), "/ai on")
        self.assertEqual(complete_slash_command("/ai ", 1), "/ai off")
        self.assertEqual(complete_slash_command("/unknown"), "/unknown")

    def test_apply_query_and_setting_commands(self):
        state = SlashState(query="order", kinds=tuple(DEFAULT_KINDS))

        result = apply_slash_command(state, "/api create order")
        self.assertTrue(result.rerun)
        self.assertEqual(result.state.query, "create order")
        self.assertEqual(result.state.kinds, ("api",))
        self.assertTrue(result.state.kind_explicit)
        self.assertEqual(result.state.scope, "oob")
        self.assertEqual(state.query, "order")

        result = apply_slash_command(state, "/ue YFSVerifyOrderUE")
        self.assertEqual(result.state.kinds, ("api",))
        self.assertEqual(result.state.scope, "ue")
        self.assertEqual(result.state.query, "YFSVerifyOrderUE")

        result = apply_slash_command(state, "/schema order")
        self.assertEqual(result.state.kinds, ("api",))
        self.assertEqual(result.state.scope, "schema")

        result = apply_slash_command(state, "/property bulk")
        self.assertEqual(result.state.kinds, ("property",))
        self.assertEqual(result.state.scope, "auto")
        self.assertTrue(result.state.kind_explicit)

        result = apply_slash_command(state, "/rest order")
        self.assertEqual(result.state.kinds, ("rest",))
        self.assertEqual(result.state.scope, "auto")

        result = apply_slash_command(state, "/all order")
        self.assertEqual(result.state.kinds, tuple(KINDS))
        self.assertEqual(result.state.scope, "all")
        self.assertTrue(result.state.kind_explicit)

        result = apply_slash_command(state, "/scope ue")
        self.assertTrue(result.rerun)
        self.assertEqual(result.state.scope, "ue")
        no_query = apply_slash_command(SlashState(), "/scope schema")
        self.assertFalse(no_query.rerun)
        self.assertEqual(no_query.state.scope, "schema")

        result = apply_slash_command(state, "/ai off")
        self.assertFalse(result.state.use_ai)
        self.assertTrue(result.rerun)
        result = apply_slash_command(result.state, "/ai")
        self.assertTrue(result.state.use_ai)
        result = apply_slash_command(result.state, "/ai toggle")
        self.assertFalse(result.state.use_ai)

        result = apply_slash_command(state, "/limit 20")
        self.assertEqual(result.state.limit, 20)
        self.assertTrue(result.rerun)
        invalid = apply_slash_command(state, "/limit 0")
        self.assertEqual(invalid.state, state)
        self.assertIn("Usage: /limit N", invalid.message)

        cleared = apply_slash_command(state, "/clear")
        self.assertTrue(cleared.clear_requested)
        self.assertEqual(cleared.state.query, "")
        self.assertFalse(cleared.rerun)
        quit_result = apply_slash_command(state, "/quit")
        self.assertFalse(quit_result.state.running)
        help_result = apply_slash_command(state, "/help")
        self.assertIn("/provider", help_result.help_text)
        self.assertIn("/scope", format_slash_help())

    def test_provider_command_reports_missing_configuration_gracefully(self):
        state = SlashState(query="order", provider="local")
        result = apply_slash_command(
            state,
            "/provider sarvam",
            provider_check=lambda provider: (
                False,
                "Sarvam ranking requires an API key in environment variable SARVAM_API_KEY.",
            ),
        )
        self.assertEqual(result.state.provider, "sarvam")
        self.assertFalse(result.rerun)
        self.assertIn("not ready", result.message)
        self.assertIn("SARVAM_API_KEY", result.message)
        self.assertEqual(state.provider, "local")

        ready = apply_slash_command(
            state,
            "/provider remote",
            provider_check=lambda provider: (True, ""),
        )
        self.assertEqual(ready.state.provider, "remote")
        self.assertTrue(ready.rerun)
        self.assertIn("Provider set to remote", ready.message)

        with patch.dict(os.environ, {"SARVAM_API_KEY": ""}, clear=False):
            ready, detail = default_provider_check("sarvam")
        self.assertFalse(ready)
        self.assertIn("SARVAM_API_KEY", detail)

        with patch.dict(
            os.environ,
            {"STERLING_MODEL": "", "STERLING_MODEL_ENDPOINT": ""},
            clear=False,
        ):
            ready, detail = default_provider_check("remote")
        self.assertFalse(ready)
        self.assertIn("model", detail.lower())


if __name__ == "__main__":
    unittest.main()
