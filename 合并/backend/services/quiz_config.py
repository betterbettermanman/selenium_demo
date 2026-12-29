"""课程测验配置。

配置与 runner 分离，后续其他课程/网站可以复用同一套采集与 AI 分析流程，
只需要新增 profile 或通过环境变量覆盖，不必修改浏览器流程代码。
"""
from __future__ import annotations

import os


DEFAULT_QUIZ_CONFIG = {
    'enabled': False,
    'auto_submit': False,
    'max_questions': 200,
    'activity_markers': ('online_test', 'test', 'exercise', 'assessment', '专题测验', '测验'),
    'question_selectors': (
        '.question-item', '.test-question', '.question', '[class*="question-item"]',
        '[class*="question-content"]', '[data-question-id]',
    ),
    'option_selectors': (
        'label', '.option', '.answer-item', '[class*="option"]', 'li',
    ),
}

# 课程/网站可在这里做窄化配置，例如以后新增某网站的题目 DOM 选择器。
QUIZ_PROFILES = {
    'GKXX': DEFAULT_QUIZ_CONFIG,
}


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, '1' if default else '0').strip().lower() in {
        '1', 'true', 'yes', 'on'
    }


def get_quiz_config(profile: str = 'GKXX') -> dict:
    """返回独立副本，避免 runner 修改全局 profile。"""
    source = QUIZ_PROFILES.get(profile, DEFAULT_QUIZ_CONFIG)
    config = dict(source)
    config['enabled'] = _env_bool('AI_QUIZ_ENABLED', bool(source.get('enabled')))
    config['auto_submit'] = _env_bool('AI_QUIZ_AUTO_SUBMIT', bool(source.get('auto_submit')))
    try:
        config['max_questions'] = max(int(os.getenv('AI_QUIZ_MAX_QUESTIONS', '200')), 1)
    except ValueError:
        config['max_questions'] = 200
    return config
