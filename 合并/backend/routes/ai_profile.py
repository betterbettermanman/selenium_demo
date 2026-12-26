import time

from flask import Blueprint, request

from models import db
from models.ai_profile import AiProfile
from models.course import Course
from services.ai_answer_service import AiAnswerError, AiAnswerService

ai_profile_bp = Blueprint('ai_profile', __name__, url_prefix='/api/ai-profiles')

SAMPLE_TEST_QUESTION = {
    'id': 'sample-1',
    'type': 'single',
    'text': '1+1=?',
    'options': [{'text': '1'}, {'text': '2'}, {'text': '3'}],
}


def _enabled(value) -> str:
    return '1' if str(value).lower() in ('1', 'true', 'yes', 'on') else '0'


def _apply(item, data, *, creating=False):
    old_provider = (item.provider or 'anthropic').strip().lower()
    if creating or 'name' in data:
        item.name = (data.get('name') or '').strip()
    if creating or 'provider' in data:
        item.provider = (data.get('provider') or 'anthropic').strip().lower()
    openai_provider = item.provider in ('openai', 'openai_compatible', 'openai-compatible', 'deepseek', 'qwen')
    provider_changed = item.provider != old_provider
    default_model = 'gpt-4o-mini' if openai_provider else 'claude-opus-5-5'
    default_key_env = 'OPENAI_API_KEY' if openai_provider else 'ANTHROPIC_API_KEY'
    if creating or 'model' in data or (provider_changed and not data.get('model')):
        item.model = (data.get('model') or default_model).strip()
    if creating or 'api_key_env' in data or (provider_changed and not data.get('api_key_env')):
        item.api_key_env = (data.get('api_key_env') or default_key_env).strip()
    if 'base_url' in data:
        item.base_url = (data.get('base_url') or '').strip() or None
    if 'system_prompt' in data:
        item.system_prompt = (data.get('system_prompt') or '').strip() or None
    if creating or 'enabled' in data:
        item.enabled = _enabled(data.get('enabled', '1'))


def apply_api_key(item, data, *, creating=False):
    """创建必须提供 Key；更新时空值保留原 Key。"""
    raw = data.get('api_key') if isinstance(data, dict) else None
    key = str(raw or '').strip()
    if creating:
        if not key:
            raise ValueError('请输入 API Key')
        item.api_key = key
        return
    if key:
        item.api_key = key


def redact_secret(message: str, secret: str | None) -> str:
    text = str(message or '')
    key = str(secret or '').strip()
    if key:
        text = text.replace(key, '****')
    return text


def run_ai_profile_test(profile, service=None) -> dict:
    """用固定样例题实测一套 AI 配置能否返回答案。"""
    started = time.perf_counter()
    answer_service = service or AiAnswerService(profile, enabled=True)
    answers = answer_service.analyze(
        course_name='配置测试',
        quiz_title='连通性样例题',
        questions=[SAMPLE_TEST_QUESTION],
    )
    if not answers:
        raise AiAnswerError('模型未返回有效答案')
    indexes = answers[0].get('option_indexes') or []
    options = SAMPLE_TEST_QUESTION['options']
    answer_text = ''
    if indexes and 0 <= int(indexes[0]) < len(options):
        answer_text = options[int(indexes[0])]['text']
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        'ok': True,
        'model': getattr(answer_service, 'model', None) or getattr(profile, 'model', ''),
        'elapsed_ms': elapsed_ms,
        'option_indexes': indexes,
        'answer_text': answer_text,
    }


def _validate(item):
    if not item.name:
        return '请输入配置名称'
    if item.provider not in {'anthropic', 'openai', 'openai_compatible', 'openai-compatible', 'deepseek', 'qwen'}:
        return '不支持的 AI 服务商，目前支持 anthropic / openai / openai_compatible'
    if not item.model:
        return '请输入模型名称'
    if not item.api_key_env or not item.api_key_env.replace('_', '').isalnum():
        return 'API 密钥环境变量名格式不正确'
    return None


@ai_profile_bp.route('', methods=['GET'])
def list_profiles():
    return {
        'code': 200,
        'data': {'list': [item.to_dict() for item in AiProfile.query.order_by(AiProfile.id.desc()).all()]},
        'message': 'success',
    }


@ai_profile_bp.route('/<int:item_id>', methods=['GET'])
def get_profile(item_id):
    item = db.session.get(AiProfile, item_id)
    if not item:
        return {'code': 404, 'message': 'AI 配置不存在'}, 404
    return {'code': 200, 'data': item.to_dict(), 'message': 'success'}


@ai_profile_bp.route('', methods=['POST'])
def create_profile():
    item = AiProfile()
    payload = request.get_json() or {}
    _apply(item, payload, creating=True)
    try:
        apply_api_key(item, payload, creating=True)
    except ValueError as exc:
        return {'code': 400, 'message': str(exc)}, 400
    error = _validate(item)
    if error:
        return {'code': 400, 'message': error}, 400
    db.session.add(item)
    db.session.commit()
    return {'code': 200, 'data': item.to_dict(), 'message': '创建成功'}


@ai_profile_bp.route('/<int:item_id>', methods=['PUT'])
def update_profile(item_id):
    item = db.session.get(AiProfile, item_id)
    if not item:
        return {'code': 404, 'message': 'AI 配置不存在'}, 404
    payload = request.get_json() or {}
    _apply(item, payload)
    apply_api_key(item, payload, creating=False)
    error = _validate(item)
    if error:
        return {'code': 400, 'message': error}, 400
    db.session.commit()
    return {'code': 200, 'data': item.to_dict(), 'message': '更新成功'}


@ai_profile_bp.route('/<int:item_id>/test', methods=['POST'])
def test_profile(item_id):
    item = db.session.get(AiProfile, item_id)
    if not item:
        return {'code': 404, 'message': 'AI 配置不存在'}, 404
    try:
        result = run_ai_profile_test(item)
        return {'code': 200, 'data': result, 'message': '测试成功'}
    except Exception as exc:
        message = redact_secret(str(exc), getattr(item, 'api_key', None))
        return {'code': 400, 'message': message or '测试失败'}, 400


@ai_profile_bp.route('/<int:item_id>', methods=['DELETE'])
def delete_profile(item_id):
    item = db.session.get(AiProfile, item_id)
    if not item:
        return {'code': 404, 'message': 'AI 配置不存在'}, 404
    if Course.query.filter_by(ai_profile_id=item_id).first():
        return {'code': 409, 'message': '该 AI 配置仍被课程引用，不能删除'}, 409
    db.session.delete(item)
    db.session.commit()
    return {'code': 200, 'message': '删除成功'}
