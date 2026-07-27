import asyncio
import hashlib
import json
import shutil
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import main
import saima_api
import saima_workflow as workflow


TEST_TEMP_BASE = Path(__file__).resolve().parent / "fixtures" / "saima_json_output_runtime"


@contextmanager
def _test_directory():
    TEST_TEMP_BASE.mkdir(parents=True, exist_ok=True)
    path = TEST_TEMP_BASE / f"case-{uuid.uuid4().hex}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


async def _unused_image(_payload):
    raise AssertionError("JSON output analysis must not call image generation")


class _RecordingLLM:
    def __init__(self, text, *, finish_reason="stop"):
        self.text = text
        self.finish_reason = finish_reason
        self.calls = []

    async def __call__(self, payload):
        self.calls.append(payload)
        return {
            "text": self.text,
            "model": "fake-json-model",
            "finish_reason": self.finish_reason,
        }


class _FakeHTTPResponse:
    content = b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "choices": [
                {
                    "message": {"content": "{}"},
                    "finish_reason": "stop",
                }
            ]
        }


class _FakeAsyncClient:
    posts = []

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def post(self, url, *, headers=None, json=None):
        self.__class__.posts.append(
            {"url": url, "headers": headers, "json": json}
        )
        return _FakeHTTPResponse()



class _RejectingAsyncClient(_FakeAsyncClient):
    posts = []

    async def post(self, url, *, headers=None, json=None):
        self.__class__.posts.append(
            {"url": url, "headers": headers, "json": json}
        )
        request = main.httpx.Request("POST", url)
        return main.httpx.Response(
            400,
            request=request,
            json={
                "error": {
                    "message": "response_format is not supported",
                    "type": "invalid_request_error",
                }
            },
        )


class _ConnectThenSuccessAsyncClient(_FakeAsyncClient):
    posts = []
    failures_remaining = 2

    async def post(self, url, *, headers=None, json=None):
        self.__class__.posts.append(
            {"url": url, "headers": headers, "json": json}
        )
        if self.__class__.failures_remaining:
            self.__class__.failures_remaining -= 1
            raise main.httpx.ConnectError("TLS connection closed before request")
        return _FakeHTTPResponse()

class _ReadTimeoutAsyncClient(_FakeAsyncClient):
    posts = []
    inits = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.__class__.inits.append(kwargs)

    async def post(self, url, *, headers=None, json=None):
        self.__class__.posts.append({"url": url, "headers": headers, "json": json})
        raise main.httpx.ReadTimeout("upstream stalled before reply")


class SaimaJSONOutputTests(unittest.TestCase):
    def _app(self, root, llm):
        app = FastAPI()
        app.include_router(
            saima_api.build_router(
                workflow=workflow,
                run_store=workflow.AtomicJSONRunStore(root / "runs.json"),
                output_dir=str(root / "output"),
                llm_callback=llm,
                image_callback=_unused_image,
            )
        )
        return app

    def _request(self, root, llm):
        output = root / "output"
        output.mkdir(parents=True, exist_ok=True)
        source = output / "当前批次.txt"
        source.write_text("本批只包含当前已连线资料", encoding="utf-8")
        with TestClient(self._app(root, llm)) as client:
            return client.post(
                "/api/saima/manual-analysis",
                json={
                    "operation": "product_profile",
                    "inputs": [
                        {
                            "asset_id": "SOURCE-JSON-1",
                            "name": source.name,
                            "absolute_path": str(source),
                            "owner": "self",
                        }
                    ],
                    "provider": "fake",
                    "model": "fake-json-model",
                },
            )

    @staticmethod
    def _valid_envelope(name="严格 JSON 产品"):
        return {
            "data": {
                "product": {"name": name},
                "facts": [],
                "gaps": [],
            },
            "markdown": "# 当前批次",
        }

    def test_manual_callback_receives_json_mode_true(self):
        with _test_directory() as root:
            llm = _RecordingLLM(
                json.dumps(self._valid_envelope(), ensure_ascii=False)
            )
            response = self._request(root, llm)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(llm.calls), 1)
        self.assertIs(llm.calls[0].get("json_mode"), True)

    def test_strict_safe_json_variants_are_parsed_without_retry(self):
        envelope = self._valid_envelope()
        encoded = json.dumps(envelope, ensure_ascii=False)
        variants = {
            "standard": encoded,
            "fenced": f"```json\n{encoded}\n```",
            "surrounded": f"以下是本批分析结果：\n{encoded}\n以上为本批结果。",
            "json_string_wrapped": json.dumps(encoded, ensure_ascii=False),
        }

        for label, text in variants.items():
            with self.subTest(label=label), _test_directory() as root:
                llm = _RecordingLLM(text)
                response = self._request(root, llm)

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.json()["data"]["product"]["name"],
                    "严格 JSON 产品",
                )
                self.assertEqual(len(llm.calls), 1)

    def test_plain_text_returns_only_length_and_stable_diagnostic_without_retry(self):
        head = "这只是自然语言说明，没有结构化结果。"
        tail = "TAIL_SENTINEL_MUST_NOT_BE_EXPOSED"
        raw_text = head + ("中间内容" * 500) + tail
        llm = _RecordingLLM(raw_text)

        with _test_directory() as root:
            response = self._request(root, llm)

        self.assertEqual(response.status_code, 422, response.text)
        detail = response.json()["detail"]
        expected_diagnostic = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]
        self.assertIn(f"诊断标识 {expected_diagnostic}", detail)
        self.assertIn(str(len(raw_text)), detail)
        self.assertNotIn(head, detail)
        self.assertNotIn("中间内容", detail)
        self.assertNotIn(tail, detail)
        self.assertEqual(len(llm.calls), 1)

    def test_multiple_different_valid_objects_are_rejected_without_retry(self):
        first = json.dumps(self._valid_envelope("产品甲"), ensure_ascii=False)
        second = json.dumps(self._valid_envelope("产品乙"), ensure_ascii=False)
        llm = _RecordingLLM(f"候选一：\n{first}\n候选二：\n{second}")

        with _test_directory() as root:
            response = self._request(root, llm)

        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("多个不同", response.json()["detail"])
        self.assertEqual(len(llm.calls), 1)

    def test_finish_reason_length_is_rejected_even_when_prefix_is_valid_json(self):
        llm = _RecordingLLM(
            json.dumps(self._valid_envelope(), ensure_ascii=False),
            finish_reason="length",
        )

        with _test_directory() as root:
            response = self._request(root, llm)

        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("截断", response.json()["detail"])
        self.assertEqual(len(llm.calls), 1)

    def test_transform_rejects_all_incomplete_finish_reasons_without_retry(self):
        valid_text = json.dumps(
            {"facts": [{"fact_id": "F-1", "statement": "不会被保存"}]},
            ensure_ascii=False,
        )
        for finish_reason in ("length", "max_tokens", "incomplete"):
            with self.subTest(finish_reason=finish_reason), _test_directory() as root:
                llm = _RecordingLLM(valid_text, finish_reason=finish_reason)
                with TestClient(self._app(root, llm)) as client:
                    response = client.post(
                        "/api/saima/transform",
                        json={
                            "operation": "extract_facts",
                            "nodes": [{"id": "source-1", "data": {"facts": []}}],
                            "target_node": {"id": "target-1", "data": {}},
                            "provider_id": "fake",
                            "model": "fake-json-model",
                        },
                    )

                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("截断", response.json()["detail"])
                self.assertEqual(len(llm.calls), 1)

    def test_canvas_llm_openai_json_mode_posts_once_and_normal_request_omits_format(self):
        async def exercise():
            structured = await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="return JSON",
                    provider="fake-openai",
                    model="fake-model",
                    json_mode=True,
                )
            )
            normal = await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="normal reply",
                    provider="fake-openai",
                    model="fake-model",
                )
            )
            return structured, normal

        _FakeAsyncClient.posts = []
        fake_provider = {
            "id": "fake-openai",
            "name": "Fake OpenAI",
            "protocol": "openai",
        }
        with (
            mock.patch.object(main, "get_api_provider", return_value=fake_provider),
            mock.patch.object(main, "is_codex_provider", return_value=False),
            mock.patch.object(main, "is_gemini_cli_provider", return_value=False),
            mock.patch.object(
                main,
                "resolve_chat_provider",
                return_value=("https://fake.invalid/v1", {"Authorization": "Bearer fake"}, "fake-model"),
            ),
            mock.patch.object(main, "effective_protocol", return_value="openai"),
            mock.patch.object(main.httpx, "AsyncClient", _FakeAsyncClient),
        ):
            structured, normal = asyncio.run(exercise())

        self.assertEqual(structured["text"], "{}")
        self.assertEqual(normal["text"], "{}")
        self.assertEqual(len(_FakeAsyncClient.posts), 2)
        self.assertEqual(
            _FakeAsyncClient.posts[0]["json"].get("response_format"),
            {"type": "json_object"},
        )
        self.assertNotIn("response_format", _FakeAsyncClient.posts[1]["json"])
        self.assertIs(_FakeAsyncClient.posts[0]["json"].get("stream"), False)
        self.assertIs(_FakeAsyncClient.posts[1]["json"].get("stream"), False)


    def test_canvas_llm_does_not_retry_without_response_format_when_upstream_rejects_it(self):
        async def exercise():
            return await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="return JSON",
                    provider="fake-openai",
                    model="fake-model",
                    json_mode=True,
                )
            )

        _RejectingAsyncClient.posts = []
        fake_provider = {
            "id": "fake-openai",
            "name": "Fake OpenAI",
            "protocol": "openai",
        }
        with (
            mock.patch.object(main, "get_api_provider", return_value=fake_provider),
            mock.patch.object(main, "is_codex_provider", return_value=False),
            mock.patch.object(main, "is_gemini_cli_provider", return_value=False),
            mock.patch.object(
                main,
                "resolve_chat_provider",
                return_value=("https://fake.invalid/v1", {"Authorization": "Bearer fake"}, "fake-model"),
            ),
            mock.patch.object(main, "effective_protocol", return_value="openai"),
            mock.patch.object(main.httpx, "AsyncClient", _RejectingAsyncClient),
        ):
            with self.assertRaises(HTTPException):
                asyncio.run(exercise())

        self.assertEqual(len(_RejectingAsyncClient.posts), 1)
        self.assertEqual(
            _RejectingAsyncClient.posts[0]["json"].get("response_format"),
            {"type": "json_object"},
        )


    def test_canvas_llm_retries_connection_stage_tls_failures_up_to_three_attempts(self):
        async def exercise():
            return await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="retry connection failure",
                    provider="fake-openai",
                    model="fake-model",
                )
            )

        async def no_delay(*_args, **_kwargs):
            return None

        _ConnectThenSuccessAsyncClient.posts = []
        _ConnectThenSuccessAsyncClient.failures_remaining = 2
        fake_provider = {
            "id": "fake-openai",
            "name": "Fake OpenAI",
            "protocol": "openai",
        }
        with (
            mock.patch.object(main, "get_api_provider", return_value=fake_provider),
            mock.patch.object(main, "is_codex_provider", return_value=False),
            mock.patch.object(main, "is_gemini_cli_provider", return_value=False),
            mock.patch.object(
                main,
                "resolve_chat_provider",
                return_value=("https://fake.invalid/v1", {"Authorization": "Bearer fake"}, "fake-model"),
            ),
            mock.patch.object(main, "effective_protocol", return_value="openai"),
            mock.patch.object(main.httpx, "AsyncClient", _ConnectThenSuccessAsyncClient),
            mock.patch.object(main.asyncio, "sleep", no_delay),
        ):
            result = asyncio.run(exercise())

        self.assertEqual(result["text"], "{}")
        self.assertEqual(len(_ConnectThenSuccessAsyncClient.posts), 3)

    def test_canvas_llm_read_timeout_returns_a_single_clear_failure(self):
        async def exercise():
            return await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="comment table analysis",
                    provider="fake-openai",
                    model="fake-model",
                )
            )

        _ReadTimeoutAsyncClient.posts = []
        _ReadTimeoutAsyncClient.inits = []
        fake_provider = {"id": "fake-openai", "name": "Fake OpenAI", "protocol": "openai"}
        with (
            mock.patch.object(main, "get_api_provider", return_value=fake_provider),
            mock.patch.object(main, "is_codex_provider", return_value=False),
            mock.patch.object(main, "is_gemini_cli_provider", return_value=False),
            mock.patch.object(
                main,
                "resolve_chat_provider",
                return_value=("https://fake.invalid/v1", {"Authorization": "Bearer fake"}, "fake-model"),
            ),
            mock.patch.object(main, "effective_protocol", return_value="openai"),
            mock.patch.object(main.httpx, "AsyncClient", _ReadTimeoutAsyncClient),
        ):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(exercise())

        self.assertEqual(caught.exception.status_code, 504)
        self.assertEqual(len(_ReadTimeoutAsyncClient.posts), 1)
        self.assertEqual(_ReadTimeoutAsyncClient.inits[0]["timeout"], main.CANVAS_LLM_REQUEST_TIMEOUT)

    def test_canvas_llm_remote_protocol_failure_is_not_retried(self):
        class RemoteProtocolClient(_FakeAsyncClient):
            posts = []

            async def post(self, url, *, headers=None, json=None):
                self.__class__.posts.append({"url": url, "headers": headers, "json": json})
                raise main.httpx.RemoteProtocolError("server disconnected before headers")

        async def exercise():
            return await main.canvas_llm(
                main.CanvasLLMRequest(
                    message="comment table analysis",
                    provider="fake-openai",
                    model="fake-model",
                )
            )

        fake_provider = {"id": "fake-openai", "name": "Fake OpenAI", "protocol": "openai"}
        with (
            mock.patch.object(main, "get_api_provider", return_value=fake_provider),
            mock.patch.object(main, "is_codex_provider", return_value=False),
            mock.patch.object(main, "is_gemini_cli_provider", return_value=False),
            mock.patch.object(
                main,
                "resolve_chat_provider",
                return_value=("https://fake.invalid/v1", {"Authorization": "Bearer fake"}, "fake-model"),
            ),
            mock.patch.object(main, "effective_protocol", return_value="openai"),
            mock.patch.object(main.httpx, "AsyncClient", RemoteProtocolClient),
        ):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(exercise())

        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(len(RemoteProtocolClient.posts), 1)
        self.assertIs(RemoteProtocolClient.posts[0]["json"].get("stream"), False)
if __name__ == "__main__":
    unittest.main()
