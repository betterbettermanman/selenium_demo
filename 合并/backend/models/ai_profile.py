from datetime import datetime

from . import db


def mask_api_key(value) -> str:
    """列表/详情只展示掩码，不回传完整密钥。"""
    key = str(value or '').strip()
    if not key:
        return ''
    if len(key) < 8:
        return '****'
    return f'{key[:3]}****{key[-4:]}'


class AiProfile(db.Model):
    """可被多门课程复用的 AI 测验分析配置。密钥优先读库，空时回退环境变量。"""

    __tablename__ = 'ai_profile'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(100), nullable=False, default='', comment='配置名称')
    provider = db.Column(db.String(32), nullable=False, default='anthropic', comment='AI 服务商')
    model = db.Column(db.String(128), nullable=False, default='claude-opus-5-5', comment='模型')
    base_url = db.Column(db.String(512), nullable=True, comment='可选 API 地址')
    api_key_env = db.Column(db.String(128), nullable=False, default='ANTHROPIC_API_KEY', comment='密钥环境变量名')
    api_key = db.Column(db.String(512), nullable=True, comment='API 密钥')
    system_prompt = db.Column(db.Text, nullable=True, comment='系统提示词')
    enabled = db.Column(db.String(8), nullable=False, default='1', comment='是否启用')
    create_time = db.Column(db.DateTime, default=datetime.now, comment='创建日期')
    update_time = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now, comment='更新日期')

    def to_dict(self):
        raw_key = (self.api_key or '').strip()
        return {
            'id': self.id,
            'name': self.name,
            'provider': self.provider,
            'model': self.model,
            'base_url': self.base_url,
            'api_key_env': self.api_key_env,
            'has_api_key': bool(raw_key),
            'api_key_masked': mask_api_key(raw_key),
            'system_prompt': self.system_prompt,
            'enabled': self.enabled,
            'create_time': self.create_time.strftime('%Y-%m-%d %H:%M:%S') if self.create_time else None,
            'update_time': self.update_time.strftime('%Y-%m-%d %H:%M:%S') if self.update_time else None,
        }
