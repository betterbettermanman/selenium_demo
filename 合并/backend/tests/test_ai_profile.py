"""AI 测验配置：密钥掩码与更新保留。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from models.ai_profile import AiProfile, mask_api_key
from routes.ai_profile import apply_api_key, redact_secret, run_ai_profile_test
from services.ai_answer_service import AiAnswerError


class AiProfileMaskTest(unittest.TestCase):
    def test_mask_normal_key(self):
        self.assertEqual(mask_api_key('sk-123456abcd'), 'sk-****abcd')

    def test_mask_short_key(self):
        self.assertEqual(mask_api_key('short'), '****')

    def test_mask_empty_key(self):
        self.assertEqual(mask_api_key(''), '')
        self.assertEqual(mask_api_key(None), '')

    def test_to_dict_hides_raw_key(self):
        item = AiProfile(
            name='考试答题',
            provider='openai',
            model='gpt-4o-mini',
            api_key_env='OPENAI_API_KEY',
            api_key='sk-123456abcd',
            enabled='1',
        )
        data = item.to_dict()
        self.assertNotIn('api_key', data)
        self.assertTrue(data['has_api_key'])
        self.assertEqual(data['api_key_masked'], 'sk-****abcd')
        self.assertNotIn('sk-123456abcd', str(data))


class AiProfileApplyKeyTest(unittest.TestCase):
    def test_create_requires_api_key(self):
        item = SimpleNamespace(api_key=None)
        with self.assertRaises(ValueError):
            apply_api_key(item, {}, creating=True)

    def test_create_saves_stripped_key(self):
        item = SimpleNamespace(api_key=None)
        apply_api_key(item, {'api_key': '  sk-123456abcd  '}, creating=True)
        self.assertEqual(item.api_key, 'sk-123456abcd')

    def test_update_blank_keeps_old_key(self):
        item = SimpleNamespace(api_key='sk-123456abcd')
        apply_api_key(item, {'api_key': ''}, creating=False)
        self.assertEqual(item.api_key, 'sk-123456abcd')
        apply_api_key(item, {}, creating=False)
        self.assertEqual(item.api_key, 'sk-123456abcd')

    def test_update_non_empty_replaces_key(self):
        item = SimpleNamespace(api_key='old-key-value')
        apply_api_key(item, {'api_key': 'sk-newkey9999'}, creating=False)
        self.assertEqual(item.api_key, 'sk-newkey9999')


class FakeAnswerService:
    def __init__(self, answers=None, error=None, model='gpt-4o-mini'):
        self.answers = answers or []
        self.error = error
        self.model = model
        self.calls = []

    def analyze(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.answers


class AiProfileConnectivityTest(unittest.TestCase):
    def test_success_returns_model_elapsed_and_answer_text(self):
        profile = SimpleNamespace(api_key='sk-123456abcd', model='gpt-4o-mini')
        service = FakeAnswerService(answers=[{
            'question_id': 'sample-1',
            'option_indexes': [1],
        }])
        result = run_ai_profile_test(profile, service=service)
        self.assertTrue(result['ok'])
        self.assertEqual(result['model'], 'gpt-4o-mini')
        self.assertEqual(result['option_indexes'], [1])
        self.assertEqual(result['answer_text'], '2')
        self.assertGreaterEqual(result['elapsed_ms'], 0)
        self.assertEqual(service.calls[0]['questions'][0]['text'], '1+1=?')

    def test_empty_answers_fail(self):
        profile = SimpleNamespace(api_key='sk-123456abcd', model='gpt-4o-mini')
        service = FakeAnswerService(answers=[])
        with self.assertRaises(AiAnswerError):
            run_ai_profile_test(profile, service=service)

    def test_error_message_redacts_api_key(self):
        message = redact_secret('调用失败: sk-123456abcd timeout', 'sk-123456abcd')
        self.assertNotIn('sk-123456abcd', message)
        self.assertIn('****', message)


if __name__ == '__main__':
    unittest.main()
