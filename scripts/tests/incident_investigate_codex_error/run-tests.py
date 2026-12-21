#!/usr/bin/env python3
"""Offline regression tests; all external execution is forbidden by mocks."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    'investigate', ROOT / 'roles/incident_investigate/files/incident-investigate.py')
iv = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(iv)
AUTH = 'incident-inspect の codex ログインが切れている(quory で incident-inspect として codex login --device-auth のやり直しが必要)'
UNKNOWN = 'codex がエラーで終了した(rc=1、診断行 1 件、種別不明)'
SECRETS = ['request-id-secret', 'cf-ray-secret', 'Bearer secret',
           'https://user:password@example.invalid/path?key=secret',
           '.'.join(map(str, [192, 0, 2, 42])), '2001:db8::42', 'PROMPT_PRIVATE']
RAW = 'ERROR: unexpected status 401 Unauthorized ' + ' '.join(SECRETS)


class Tests(unittest.TestCase):
    def test_classification(self):
        cases = [
            ('unexpected status 401', AUTH), ('401 Unauthorized', AUTH),
            ('refresh token has expired', AUTH),
            ('refresh token has already been used', AUTH),
            ('refresh token is invalid', AUTH), ('refresh token is revoked', AUTH),
            ('access token could not be refreshed.', AUTH),
            ('Please log out and sign in again', AUTH),
            ('unexpected status 429', 'codex が HTTP 429 を返した(rate limit)'),
            ('last status: 503', 'codex が HTTP 503 を返した(サーバー側)'),
            ('unexpected status 400: model is not supported', 'codex が HTTP 400 を返した(モデルが使えない)'),
            ('unexpected status 403', 'codex が HTTP 403 を返した'),
            ('error sending request', 'codex が OpenAI へ接続できなかった'),
            ('stream disconnected', 'codex が OpenAI へ接続できなかった'),
            ('refresh token failed: error sending request', 'codex が OpenAI へ接続できなかった'),
            ('access token could not be refreshed: network timeout', UNKNOWN),
            ('access token could not be refreshed. Network timeout', UNKNOWN),
            ('refresh token failed: timeout', UNKNOWN),
            ('refresh token failed: network timeout', UNKNOWN),
            ('job 401 failed', UNKNOWN), ('unknown', UNKNOWN),
        ]
        for message, expected in cases:
            for prefix in ['ERROR: ', '\x1b[31mERROR:\x1b[0m ',
                           '2026-12-21T10:00:00Z ERROR codex_core::client: ']:
                with self.subTest(message=message, prefix=prefix):
                    self.assertEqual(iv.classify_codex_error(prefix + message, 1), expected)

    def test_typical_auth_failures(self):
        # Reviewer指定の典型文。実出力では未確認の推定fixture。
        messages = [
            'Your access token could not be refreshed because your refresh token was already used. Please log out and sign in again.',
            'Your access token could not be refreshed because your refresh token was revoked. Please log out and sign in again.',
            'Your access token could not be refreshed. Please log out and sign in again.',
            'Your access token could not be refreshed because you have since logged out or signed in to another account. Please sign in again.',
            'Failed to refresh token: 401 Unauthorized: {...}',
            'refresh token was already used', 'refresh token was revoked',
        ]
        for message in messages:
            for prefix in ['ERROR: ', '2026-12-21T10:00:00Z ERROR codex_core::client: ']:
                with self.subTest(message=message, prefix=prefix):
                    self.assertEqual(iv.classify_codex_error(prefix + 'context: ' + message, 1), AUTH)

    def test_priority(self):
        levels = [
            ('ERROR: unexpected status 401', AUTH),
            ('ERROR: unexpected status 429', 'codex が HTTP 429 を返した(rate limit)'),
            ("ERROR: The 'example-model' model is not supported when using Codex with a ChatGPT account.",
             'codex のモデルが使えない(このアカウントで未対応)'),
            ('ERROR: stream disconnected', 'codex が OpenAI へ接続できなかった'),
            ('ERROR: unknown', UNKNOWN),
        ]
        for index, (_, expected) in enumerate(levels):
            lines = [line for line, _ in levels[index:]]
            for ordered in [lines, list(reversed(lines))]:
                with self.subTest(index=index, ordered=ordered):
                    self.assertEqual(iv.classify_codex_error('\n'.join(ordered), 1), expected)

    def test_classification_failure_still_saves(self):
        for raw in [None, 42, {'private': 'raw-secret'}, b'raw-secret']:
            with self.subTest(raw=raw):
                result, artifact, payload, snapshots = self.run_bundle(raw=raw)
                self.assertEqual(result, 'processed_failed')
                self.assertEqual(artifact['status'], 'failed')
                self.assertTrue(artifact['notification']['sent'])
                self.assertTrue(payload['iv_codex_error'].endswith(
                    'codex がエラーで終了した(rc=1、診断分類失敗)'))
                self.assertEqual(len(snapshots), 4)
                for text in snapshots:
                    self.assertIn(payload['iv_codex_error'], text)
                    self.assertNotIn('raw-secret', text)
        with patch.object(iv, 'classify_codex_error', side_effect=RuntimeError('exception-secret')):
            _, artifact, payload, snapshots = self.run_bundle()
        self.assertIn('診断分類失敗', payload['iv_codex_error'])
        for text in snapshots + [json.dumps(payload)]:
            self.assertNotIn('exception-secret', text)

    def test_observed_unsupported_model(self):
        # 本文のみOperatorが実出力で観測。診断行の外形は合成fixture。
        detail = "The 'gpt-5.5' model is not supported when using Codex with a ChatGPT account."
        cases = [
            (detail, 'codex のモデルが使えない(このアカウントで未対応)'),
            ('unexpected status 400 Bad Request: ' + json.dumps({'detail': detail}),
             'codex が HTTP 400 を返した(モデルが使えない)'),
        ]
        for message, expected in cases:
            for prefix in ['ERROR: ', '\x1b[31mERROR:\x1b[0m ',
                           '2026-12-21T10:00:00Z ERROR codex_core::client: ']:
                with self.subTest(message=message, prefix=prefix):
                    result = iv.classify_codex_error(prefix + message + ' '.join(SECRETS), 1)
                    self.assertEqual(result, expected)
                    self.assertNotIn('gpt-5.5', result)
                    for secret in SECRETS:
                        self.assertNotIn(secret, result)
        self.assertEqual(iv.classify_codex_error(detail, 1),
                         'codex がエラーで終了した(rc=1、診断行 0 件、種別不明)')

    def test_body_and_limits(self):
        for raw in ['model mentions 401 Unauthorized', 'ERROR: job output contains 401',
                    'codex\n401 Unauthorized\nERROR: explanation contains 401',
                    'tool output\nERROR: unrelated error 401']:
            self.assertNotEqual(iv.classify_codex_error(raw, 1), AUTH)
        # Identical diagnostic syntax cannot be distinguished from quoted tool output.
        self.assertEqual(iv.classify_codex_error('tool output\nERROR: unexpected status 401', 1), AUTH)
        self.assertEqual(iv.classify_codex_error('prefixERROR: unexpected status 401', 1),
                         'codex がエラーで終了した(rc=1、診断行 0 件、種別不明)')
        self.assertEqual(iv.classify_codex_error('ERROR: unknown\nERROR: unknown', -9),
                         'codex がエラーで終了した(rc=-9、診断行 2 件、種別不明)')

    def test_no_raw_copy(self):
        for message in [RAW, 'ERROR: last status: 429 ', 'ERROR: error sending request ', 'ERROR: unknown ']:
            result = iv.classify_codex_error(message + ' '.join(SECRETS), 1)
            for secret in SECRETS:
                self.assertNotIn(secret, result)

    def run_bundle(self, response=None, invocation_error=None, notify_fails=False, raw=RAW):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = dict(artifact_dir=tmp, semaphore_context_dir=tmp,
                       semaphore_query_bin='forbidden', semaphore_query_timeout_s=1,
                       dispatch_ssh_alias='offline')
            payloads = []
            snapshots = []
            original_write = iv.write_artifact

            def save(*args):
                original_write(*args)
                snapshots.append((Path(tmp) / 'semaphore-7.json').read_text())
                snapshots.append((Path(tmp) / 'semaphore-7.md').read_text())

            def notify(cfg, task_id, artifact, codex_error, wait_error):
                payloads.append(iv.build_notify_payload(cfg, task_id, artifact, codex_error, wait_error))
                if notify_fails:
                    raise RuntimeError('offline notification failure')

            with patch.object(iv.subprocess, 'run', side_effect=AssertionError('external execution')), \
                    patch.object(iv, 'run_semaphore_query', return_value=(0, '7|template|playbook|error|start|end', '')), \
                    patch.object(iv, 'build_semaphore_context_text', return_value='offline context'), \
                    patch.object(iv, 'invoke_llm', return_value=(1, response, raw, invocation_error)), \
                    patch.object(iv, 'send_investigation_notification', side_effect=notify), \
                    patch.object(iv, 'write_artifact', side_effect=save):
                result = iv.process_bundle(cfg, 7, tmp)
            artifact = json.loads((Path(tmp) / 'semaphore-7.json').read_text())
            return result, artifact, payloads[0], snapshots

    def test_artifacts_and_notification(self):
        for fails in [False, True]:
            with self.subTest(fails=fails):
                result, artifact, payload, snapshots = self.run_bundle(notify_fails=fails)
                self.assertEqual(result, 'processed_failed')
                self.assertEqual(artifact['status'], 'failed')
                self.assertEqual(artifact['notification']['sent'], not fails)
                self.assertIn(AUTH, payload['iv_codex_error'])
                self.assertIn('LLM invocation problem: ' + payload['iv_codex_error'], artifact['notes'])
                self.assertEqual(len(snapshots), 4)
                for text in snapshots + [json.dumps(payload, ensure_ascii=False)]:
                    self.assertIn(AUTH, text)
                    for secret in SECRETS:
                        self.assertNotIn(secret, text)

    def test_nonzero_valid_json_unchanged(self):
        response = json.dumps(dict(observations='observed', verdict='result', confidence='low',
                                   known_condition=dict(suspected=False, reason='none')))
        result, artifact, payload, _ = self.run_bundle(response=response)
        self.assertEqual(result, 'processed_ok')
        self.assertEqual(artifact['status'], 'new')
        self.assertEqual(artifact['llm_rc'], 1)
        self.assertEqual(payload['iv_codex_error'], '')

    def test_invocation_errors_unchanged(self):
        for error in ['codex invocation timed out after 1s', 'codex invocation failed to start: offline']:
            _, artifact, payload, _ = self.run_bundle(invocation_error=error)
            self.assertEqual(payload['iv_codex_error'], error)
            self.assertEqual(artifact['notes'], ['LLM invocation problem: ' + error])


if __name__ == '__main__':
    unittest.main()
