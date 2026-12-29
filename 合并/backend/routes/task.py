import io
from datetime import datetime

from flask import Blueprint, request, current_app, send_file, make_response
from openpyxl import Workbook

from models import db
from models.course import Course
from models.task import Task
from models.website import Website
from services.task_runner import (
    get_runner,
    is_task_running,
    resend_sms_code,
    start_task,
    stop_task,
    submit_sms_code,
)
from services.task_runner import RunnerPhase
from services.task_browser import close_task_browser, open_task_browser
from services.task_scheduler import normalize_schedule_type
from services.user_account_sync import sync_user_account_from_task
from utils.perf_log import track_phase

task_bp = Blueprint('task', __name__, url_prefix='/api/tasks')


def _apply_task_filters(query, keyword='', status='', schedule_type=''):
    if keyword:
        kw = f'%{keyword}%'
        query = query.filter(
            db.or_(
                Task.nick_name.like(kw),
                Task.username.like(kw),
                Task.organ_name.like(kw),
                Task.website_code.like(kw),
                Task.remark.like(kw),
                Website.name.like(kw),
                Course.name.like(kw),
            )
        )
    if status:
        query = query.filter(Task.status == status)
    if schedule_type:
        query = query.filter(Task.schedule_type == schedule_type)
    return query


def _build_joined_task_query(keyword='', status='', schedule_type='', defer_courses=False):
    query = (
        db.session.query(Task, Website, Course)
        .select_from(Task)
        .outerjoin(Website, Task.website_code == Website.code)
        .outerjoin(
            Course,
            db.and_(Task.class_id == Course.class_id, Task.website_code == Course.website_code),
        )
    )
    if defer_courses:
        # 列表不需要课表 JSON，减少远程库传输与反序列化
        query = query.options(
            db.defer(Task.courses),
            db.defer(Course.courses),
        )
    return _apply_task_filters(query, keyword, status, schedule_type).order_by(Task.id.desc())


def _compose_task_dict(
    task, website=None, course=None, include_runtime=True, include_courses=True
):
    task_dict = task.to_dict(include_courses=include_courses)
    task_dict['website_id'] = website.id if website else None
    task_dict['website_name'] = website.name if website else ''
    task_dict['course_id'] = course.id if course else None
    task_dict['course_name'] = course.name if course else ''
    task_dict['enable_sms_code'] = website.enable_sms_code if website else '0'
    task_dict['ai_profile_id'] = course.ai_profile_id if course else None
    task_dict['ai_profile_name'] = ''
    if course and course.ai_profile_id:
        from models.ai_profile import AiProfile
        profile = db.session.get(AiProfile, course.ai_profile_id)
        task_dict['ai_profile_name'] = profile.name if profile else ''
    if include_runtime:
        task_dict['is_running'] = is_task_running(task.id)
        runner = get_runner(task.id)
        task_dict['waiting_sms'] = (
            runner is not None and runner.phase == RunnerPhase.WAITING_SMS
        )
    return task_dict


def _enrich_task_dict(task):
    website = Website.query.filter_by(code=task.website_code).first()
    course = None
    if task.class_id and task.website_code:
        course = Course.query.filter_by(
            class_id=task.class_id,
            website_code=task.website_code,
        ).first()
    return _compose_task_dict(task, website, course)


def _build_task_query(keyword='', status='', schedule_type=''):
    query = Task.query
    if keyword:
        kw = f'%{keyword}%'
        query = query.outerjoin(Website, Task.website_code == Website.code)
        query = query.outerjoin(
            Course,
            db.and_(Task.class_id == Course.class_id, Task.website_code == Course.website_code),
        )
        query = query.filter(
            db.or_(
                Task.nick_name.like(kw),
                Task.username.like(kw),
                Task.organ_name.like(kw),
                Task.website_code.like(kw),
                Task.remark.like(kw),
                Website.name.like(kw),
                Course.name.like(kw),
            )
        ).distinct()
    if status:
        query = query.filter(Task.status == status)
    if schedule_type:
        query = query.filter(Task.schedule_type == schedule_type)
    return query.order_by(Task.id.desc())


def _parse_is_charged(value) -> str:
    return '1' if str(value) in ('1', 'true', 'True', True) else '0'


def _parse_price(value):
    if value is None or value == '':
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    if num < 0 or num != int(num):
        return False
    return int(num)


def _resolve_website_and_course(website_id, course_id):
    if not website_id:
        return None, {'code': 400, 'message': '请选择网站'}, 400
    if not course_id:
        return None, {'code': 400, 'message': '请选择课程'}, 400

    website = Website.query.get(website_id)
    if not website:
        return None, {'code': 404, 'message': '网站不存在'}, 404

    course = Course.query.get(course_id)
    if not course:
        return None, {'code': 404, 'message': '课程不存在'}, 404

    if course.website_code != website.code:
        return None, {'code': 400, 'message': '课程不属于所选网站'}, 400

    return (website, course), None


@task_bp.route('', methods=['GET'])
def list_tasks():
    page = request.args.get('page', 1, type=int)
    page_size = request.args.get('page_size', 10, type=int)
    keyword = request.args.get('keyword', '', type=str).strip()
    status = request.args.get('status', '', type=str).strip()
    schedule_raw = (request.args.get('schedule_type', '') or '').strip()
    schedule_type = normalize_schedule_type(schedule_raw) if schedule_raw else ''

    with track_phase('build_query'):
        query = _build_joined_task_query(
            keyword, status, schedule_type=schedule_type, defer_courses=True
        )

    with track_phase('paginate', page=page, page_size=page_size):
        pagination = query.paginate(
            page=page, per_page=page_size, error_out=False
        )

    with track_phase('compose', items=len(pagination.items)):
        task_list = [
            _compose_task_dict(task, website, course, include_courses=False)
            for task, website, course in pagination.items
        ]

    return {
        'code': 200,
        'data': {
            'list': task_list,
            'total': pagination.total,
            'page': page,
            'page_size': page_size,
        },
        'message': 'success',
    }


@task_bp.route('/export', methods=['GET'])
def export_tasks():
    keyword = request.args.get('keyword', '', type=str).strip()
    status = request.args.get('status', '', type=str).strip()
    schedule_raw = (request.args.get('schedule_type', '') or '').strip()
    schedule_type = normalize_schedule_type(schedule_raw) if schedule_raw else ''
    tasks = _build_joined_task_query(
        keyword, status, schedule_type=schedule_type, defer_courses=True
    ).all()

    headers = [
        'ID', '网站名称', '课程名称', '姓名', '单位名称', '账号', '密码',
        '无头模式', '是否收费', '价格', '进度', '状态', '调度', '备注', '创建时间', '完成时间', '更新时间',
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = '任务列表'
    ws.append(headers)

    for task, website, course in tasks:
        row = _compose_task_dict(
            task, website, course, include_runtime=False, include_courses=False
        )
        ws.append([
            row.get('id', ''),
            row.get('website_name', ''),
            row.get('course_name', ''),
            row.get('nick_name', ''),
            row.get('organ_name', ''),
            row.get('username', ''),
            row.get('password', ''),
            '无头' if row.get('is_head') == '1' else '有头',
            '是' if row.get('is_charged') == '1' else '否',
            row.get('price') if row.get('price') is not None else '',
            row.get('progress') or '',
            '完成' if row.get('status') == '2' else '未完成',
            {'manual': '手动', 'daily': '每日', 'monthly': '每月'}.get(
                row.get('schedule_type') or 'manual', row.get('schedule_type') or '手动'
            ),
            row.get('remark', ''),
            row.get('create_time', ''),
            row.get('completed_time', ''),
            row.get('update_time', ''),
        ])

    mem = io.BytesIO()
    wb.save(mem)
    mem.seek(0)
    filename = f'任务列表_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    response = make_response(send_file(
        mem,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename,
    ))
    response.headers['X-Total-Count'] = str(len(tasks))
    return response


@task_bp.route('/<int:item_id>', methods=['GET'])
def get_task(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404
    return {'code': 200, 'data': _enrich_task_dict(item), 'message': 'success'}


@task_bp.route('', methods=['POST'])
def create_task():
    data = request.get_json() or {}
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '').strip()
    remark = data.get('remark')
    nick_name = (data.get('nick_name') or '').strip()
    organ_name = (data.get('organ_name') or '').strip() or None
    is_charged = _parse_is_charged(data.get('is_charged', '0'))
    price = _parse_price(data.get('price'))
    if price is False:
        return {'code': 400, 'message': '价格须为非负整数'}, 400

    if not username:
        return {'code': 400, 'message': '请输入账号'}, 400
    if not password:
        return {'code': 400, 'message': '请输入密码'}, 400

    result, error = _resolve_website_and_course(data.get('website_id'), data.get('course_id'))
    if error:
        return error
    website, course = result
    quiz_enabled = str(data.get('quiz_analysis_enabled', '0')).lower() in ('1', 'true', 'yes', 'on')
    if quiz_enabled and not course.ai_profile_id:
        return {'code': 400, 'message': '请先为课程绑定 AI 测验配置'}, 400

    schedule_type = normalize_schedule_type(data.get('schedule_type', 'manual'))
    if not schedule_type:
        return {'code': 400, 'message': '调度类型须为 manual / daily / monthly'}, 400

    item = Task(
        nick_name=nick_name,
        organ_name=organ_name,
        username=username,
        password=password,
        remark=remark,
        website_code=website.code,
        class_id=course.class_id,
        courses=course.courses,
        is_head=data.get('is_head', '1'),
        is_charged=is_charged,
        price=price,
        status='1',
        schedule_type=schedule_type,
        quiz_analysis_enabled='1' if str(data.get('quiz_analysis_enabled', '0')).lower() in ('1', 'true', 'yes', 'on') else '0',
    )
    db.session.add(item)
    sync_user_account_from_task(
        website_code=website.code,
        username=username,
        password=password,
        nick_name=nick_name,
        organ_name=organ_name,
    )
    db.session.commit()
    return {'code': 200, 'data': _enrich_task_dict(item), 'message': '创建成功'}


@task_bp.route('/<int:item_id>', methods=['PUT'])
def update_task(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    data = request.get_json() or {}

    if 'website_id' in data or 'course_id' in data:
        website_id = data.get('website_id')
        course_id = data.get('course_id')
        if not website_id and item.website_code:
            website = Website.query.filter_by(code=item.website_code).first()
            website_id = website.id if website else None
        if not course_id and item.class_id and item.website_code:
            course = Course.query.filter_by(
                class_id=item.class_id,
                website_code=item.website_code,
            ).first()
            course_id = course.id if course else None
        result, error = _resolve_website_and_course(website_id, course_id)
        if error:
            return error
        website, course = result
        item.website_code = website.code
        item.class_id = course.class_id
        item.courses = course.courses

    if 'username' in data:
        username = (data.get('username') or '').strip()
        if not username:
            return {'code': 400, 'message': '请输入账号'}, 400
        item.username = username
    if 'password' in data:
        password = (data.get('password') or '').strip()
        if not password:
            return {'code': 400, 'message': '请输入密码'}, 400
        item.password = password
    if 'remark' in data:
        item.remark = data['remark']

    if 'is_charged' in data:
        item.is_charged = _parse_is_charged(data.get('is_charged'))
    if 'price' in data:
        price = _parse_price(data.get('price'))
        if price is False:
            return {'code': 400, 'message': '价格须为非负整数'}, 400
        item.price = price

    if 'quiz_analysis_enabled' in data:
        enabled = str(data.get('quiz_analysis_enabled')).lower() in ('1', 'true', 'yes', 'on')
        current_course = Course.query.filter_by(
            website_code=item.website_code, class_id=item.class_id
        ).first()
        if enabled and (not current_course or not current_course.ai_profile_id):
            return {'code': 400, 'message': '请先为课程绑定 AI 测验配置'}, 400
        item.quiz_analysis_enabled = '1' if enabled else '0'

    simple_fields = ['nick_name', 'organ_name', 'is_head', 'no_play_videos']
    for field in simple_fields:
        if field in data:
            setattr(item, field, data[field])

    if 'status' in data:
        status = str(data.get('status') or '').strip()
        if status not in ('1', '2'):
            return {'code': 400, 'message': '状态须为未完成或完成'}, 400
        item.status = status
        if status == '2':
            item.completed_time = datetime.now()

    if 'schedule_type' in data:
        schedule_type = normalize_schedule_type(data.get('schedule_type'))
        if not schedule_type:
            return {'code': 400, 'message': '调度类型须为 manual / daily / monthly'}, 400
        item.schedule_type = schedule_type

    sync_user_account_from_task(
        website_code=item.website_code,
        username=item.username,
        password=item.password,
        nick_name=item.nick_name,
        organ_name=item.organ_name,
    )
    db.session.commit()
    return {'code': 200, 'data': _enrich_task_dict(item), 'message': '更新成功'}


@task_bp.route('/<int:item_id>/quiz-analysis', methods=['GET'])
def get_quiz_analysis(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404
    return {
        'code': 200,
        'data': item.quiz_analysis or {'status': 'not_started', 'items': []},
        'message': 'success',
    }


@task_bp.route('/<int:item_id>/start', methods=['POST'])
def start_task_api(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    app = current_app._get_current_object()
    ok, result = start_task(item_id, app, source='manual')
    if not ok:
        return {'code': 400, 'message': result.get('message', '启动失败')}, 400

    return {
        'code': 200,
        'data': {
            **_enrich_task_dict(item),
            'need_sms': result.get('need_sms', False),
        },
        'message': result.get('message', '任务已启动'),
    }


@task_bp.route('/<int:item_id>/sms-code', methods=['POST'])
def submit_sms_code_api(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    data = request.get_json() or {}
    code = (data.get('code') or '').strip()
    if not code:
        return {'code': 400, 'message': '请输入手机验证码'}, 400

    app = current_app._get_current_object()
    ok, msg = submit_sms_code(item_id, code, app)
    if not ok:
        return {'code': 400, 'message': msg}, 400

    return {
        'code': 200,
        'data': _enrich_task_dict(item),
        'message': msg,
    }


@task_bp.route('/<int:item_id>/stop', methods=['POST'])
def stop_task_api(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    app = current_app._get_current_object()
    ok, msg = stop_task(item_id, app)
    if not ok:
        return {'code': 400, 'message': msg}, 400

    return {
        'code': 200,
        'data': _enrich_task_dict(item),
        'message': msg,
    }


@task_bp.route('/<int:item_id>/resend-sms', methods=['POST'])
def resend_sms_code_api(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    app = current_app._get_current_object()
    ok, msg = resend_sms_code(item_id, app)
    if not ok:
        return {'code': 400, 'message': msg}, 400

    return {'code': 200, 'message': msg}


@task_bp.route('/<int:item_id>/open-browser', methods=['POST'])
def open_task_browser_api(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    website = Website.query.filter_by(code=item.website_code).first() if item.website_code else None
    if not website:
        return {'code': 400, 'message': '任务未关联网站或网站不存在'}, 400

    ok, msg = open_task_browser(item, website)
    if not ok:
        return {'code': 400, 'message': msg}, 400

    return {
        'code': 200,
        'data': _enrich_task_dict(item),
        'message': msg,
    }


@task_bp.route('/<int:item_id>', methods=['DELETE'])
def delete_task(item_id):
    item = Task.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '任务不存在'}, 404

    close_task_browser(item_id)
    db.session.delete(item)
    db.session.commit()
    return {'code': 200, 'message': '删除成功'}
