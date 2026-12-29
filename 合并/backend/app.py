from flask import Flask, send_from_directory
from flask_cors import CORS
from sqlalchemy import text
import logging
import os

from config import Config
from models import db
from routes.website import website_bp
from routes.course import course_bp
from routes.task import task_bp
from routes.user_account import user_account_bp
from routes.scheduler import scheduler_bp
from routes.stats import stats_bp
from routes.ai_profile import ai_profile_bp
from utils.logging_setup import setup_logging
from utils.perf_log import setup_perf_logging
import services.runners  # noqa: F401  注册任务执行器

STATIC_DIR = os.path.join(os.path.dirname(__file__), 'static')


def create_app():
    setup_logging()
    app = Flask(__name__)
    app.config.from_object(Config)

    CORS(app, resources={r'/api/*': {'origins': '*'}})
    db.init_app(app)
    setup_perf_logging(app, app.config['SQLALCHEMY_DATABASE_URI'])

    app.register_blueprint(website_bp)
    app.register_blueprint(course_bp)
    app.register_blueprint(task_bp)
    app.register_blueprint(user_account_bp)
    app.register_blueprint(scheduler_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(ai_profile_bp)
    _register_health_route(app)
    _register_frontend_routes(app)

    return app


def _ensure_task_schedule_type_column():
    """兼容已有库：无 schedule_type 列时自动补充。"""
    try:
        exists = db.session.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'task' AND COLUMN_NAME = 'schedule_type'"
        )).scalar()
        if not exists:
            db.session.execute(text(
                "ALTER TABLE `task` "
                "ADD COLUMN `schedule_type` VARCHAR(16) NOT NULL DEFAULT 'manual' "
                "COMMENT '调度类型（manual：手动，daily：每日，monthly：每月）' "
                "AFTER `status`"
            ))
            db.session.commit()
            logging.info('已自动添加 task.schedule_type 字段')
    except Exception as exc:
        db.session.rollback()
        logging.warning('检查/添加 schedule_type 失败: %s', exc)


def _ensure_ai_quiz_columns():
    """兼容已有库：补充 AI 配置表及课程/任务测验字段。"""
    try:
        db.session.execute(text(
            "CREATE TABLE IF NOT EXISTS `ai_profile` ("
            "`id` INT NOT NULL AUTO_INCREMENT, `name` VARCHAR(100) NOT NULL, "
            "`provider` VARCHAR(32) NOT NULL DEFAULT 'anthropic', "
            "`model` VARCHAR(128) NOT NULL DEFAULT 'claude-opus-5-5', "
            "`base_url` VARCHAR(512) NULL, `api_key_env` VARCHAR(128) NOT NULL DEFAULT 'ANTHROPIC_API_KEY', "
            "`api_key` VARCHAR(512) NULL, "
            "`system_prompt` TEXT NULL, `enabled` VARCHAR(8) NOT NULL DEFAULT '1', "
            "`create_time` DATETIME NULL, `update_time` DATETIME NULL, PRIMARY KEY (`id`))"
            " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
        ))
        columns = db.session.execute(text(
            "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('course', 'task', 'ai_profile')"
        )).all()
        existing = {(row[0], row[1]) for row in columns}
        if ('ai_profile', 'api_key') not in existing:
            db.session.execute(text(
                "ALTER TABLE `ai_profile` ADD COLUMN `api_key` VARCHAR(512) NULL COMMENT 'API 密钥'"
            ))
        if ('course', 'ai_profile_id') not in existing:
            db.session.execute(text(
                "ALTER TABLE `course` ADD COLUMN `ai_profile_id` INT NULL COMMENT 'AI 测验配置 ID', "
                "ADD INDEX `idx_course_ai_profile` (`ai_profile_id`)"
            ))
        if ('task', 'quiz_analysis_enabled') not in existing:
            db.session.execute(text(
                "ALTER TABLE `task` ADD COLUMN `quiz_analysis_enabled` VARCHAR(8) NOT NULL DEFAULT '0' "
                "COMMENT '是否分析专题测验'"
            ))
        if ('task', 'quiz_analysis') not in existing:
            db.session.execute(text(
                "ALTER TABLE `task` ADD COLUMN `quiz_analysis` JSON NULL COMMENT '专题测验及 AI 分析结果'"
            ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logging.warning('检查/添加 AI 测验字段失败: %s', exc)


def _ensure_task_create_time_index():
    """兼容已有库：无 create_time 索引时自动补充，加速按接单日统计。"""
    try:
        exists = db.session.execute(text(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'task' AND INDEX_NAME = 'idx_task_create_time'"
        )).scalar()
        if not exists:
            db.session.execute(text(
                "ALTER TABLE `task` ADD INDEX `idx_task_create_time` (`create_time`)"
            ))
            db.session.commit()
            logging.info('已自动添加 task.idx_task_create_time 索引')
    except Exception as exc:
        db.session.rollback()
        logging.warning('检查/添加 idx_task_create_time 失败: %s', exc)


def _warmup_db():
    """启动时预热连接池，减少首次请求冷启动耗时。"""
    try:
        db.session.execute(text('SELECT 1'))
        db.session.remove()
        logging.info('数据库连接池预热完成')
    except Exception as exc:
        logging.warning('数据库连接池预热失败: %s', exc)


def _register_health_route(app):
    @app.route('/api/health', methods=['GET'])
    def health_check():
        try:
            db.session.execute(text('SELECT 1'))
            db.session.remove()
            return {'code': 200, 'message': 'ok'}
        except Exception as exc:
            logging.warning('健康检查失败: %s', exc)
            return {'code': 503, 'message': 'database unavailable'}, 503


def _register_frontend_routes(app):
    """打包后由 Flask 托管前端静态资源（backend/static）。"""
    if not os.path.isdir(STATIC_DIR):
        return

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>')
    def serve_frontend(path):
        if path.startswith('api') or path.startswith('api/'):
            return {'code': 404, 'message': '接口不存在'}, 404
        file_path = os.path.join(STATIC_DIR, path)
        if path and os.path.isfile(file_path):
            return send_from_directory(STATIC_DIR, path)
        return send_from_directory(STATIC_DIR, 'index.html')

    logging.info('已加载前端静态资源: %s', STATIC_DIR)


app = create_app()

with app.app_context():
    try:
        db.create_all()
        _ensure_task_schedule_type_column()
        _ensure_ai_quiz_columns()
        _ensure_task_create_time_index()
        _warmup_db()
    except Exception as exc:
        logging.warning('应用初始化数据库失败: %s', exc)

try:
    from services.task_scheduler import init_scheduler
    init_scheduler(app)
except Exception as exc:
    logging.warning('调度器初始化失败: %s', exc)


if __name__ == '__main__':
    import sys

    debug = os.getenv('FLASK_DEBUG', '1') == '1'
    port = int(os.getenv('PORT', '6002' if debug else '6001'))
    # PyCharm/pydev 调试时禁用 reloader：子进程重连会因中文路径等触发 UnicodeDecodeError
    under_debugger = (
        os.environ.get('PYCHARM_HOSTED') == '1'
        or 'pydevd' in sys.modules
        or sys.gettrace() is not None
    )
    use_reloader = debug and not under_debugger
    if os.path.isdir(STATIC_DIR):
        logging.info('生产模式: http://0.0.0.0:%s', port)
    else:
        logging.info('开发模式 API: http://0.0.0.0:%s (请单独启动前端 Vite)', port)
    if under_debugger:
        logging.info('检测到调试器，已关闭 Flask reloader')
    app.run(host='0.0.0.0', port=port, debug=debug, use_reloader=use_reloader)
