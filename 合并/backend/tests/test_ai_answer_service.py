import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.ai_answer_service import AiAnswerError, AiAnswerService, _json_from_text, normalize_answers


class AiAnswerServiceTest(unittest.TestCase):
    def setUp(self):
        self.questions = [{
            'id': 'q1',
            'type': 'single',
            'text': '1+1=?',
            'options': [{'text': '1'}, {'text': '2'}],
        }]

    def test_parse_json_code_block(self):
        self.assertEqual(_json_from_text('```json\n{"answers": []}\n```'), {'answers': []})

    def test_normalize_filters_unknown_and_invalid_indexes(self):
        result = normalize_answers({
            'answers': [
                {'question_id': 'q1', 'option_indexes': [1, 1, 9], 'confidence': 2},
                {'question_id': 'unknown', 'option_indexes': [0]},
            ]
        }, self.questions)
        self.assertEqual(result[0]['option_indexes'], [1])
        self.assertEqual(result[0]['confidence'], 1.0)

    def test_missing_answers_rejected(self):
        with self.assertRaises(AiAnswerError):
            normalize_answers({}, self.questions)

    def test_openai_provider_uses_openai_defaults(self):
        service = AiAnswerService(profile=type('Profile', (), {
            'provider': 'openai_compatible',
            'model': 'deepseek-chat',
            'api_key_env': 'DEEPSEEK_API_KEY',
            'base_url': 'https://example.test/v1',
            'enabled': '1',
        })(), enabled=True, api_key='test-key')
        self.assertTrue(service._uses_openai_protocol())
        self.assertEqual(service.model, 'deepseek-chat')
        self.assertEqual(service.api_key_env, 'DEEPSEEK_API_KEY')
        self.assertEqual(service.base_url, 'https://example.test/v1')

    def test_profile_api_key_preferred_over_env(self):
        import os
        os.environ['DEEPSEEK_API_KEY'] = 'env-key-should-not-win'
        service = AiAnswerService(profile=type('Profile', (), {
            'provider': 'openai_compatible',
            'model': 'deepseek-chat',
            'api_key_env': 'DEEPSEEK_API_KEY',
            'api_key': 'db-key-should-win',
            'base_url': 'https://example.test/v1',
            'enabled': '1',
        })(), enabled=True)
        self.assertEqual(service.api_key, 'db-key-should-win')

    def test_env_api_key_used_when_profile_key_empty(self):
        import os
        os.environ['DEEPSEEK_API_KEY'] = 'env-fallback-key'
        service = AiAnswerService(profile=type('Profile', (), {
            'provider': 'openai_compatible',
            'model': 'deepseek-chat',
            'api_key_env': 'DEEPSEEK_API_KEY',
            'api_key': '',
            'base_url': 'https://example.test/v1',
            'enabled': '1',
        })(), enabled=True)
        self.assertEqual(service.api_key, 'env-fallback-key')


if __name__ == '__main__':
    unittest.main()
