from flask import Blueprint, request

from models import db
from models.ai_profile import AiProfile
from models.course import Course
from models.website import Website
from utils.json_validate import validate_json_object_or_array
from utils.perf_log import track_phase

course_bp = Blueprint('course', __name__, url_prefix='/api/courses')


def _compose_course_dict(item, website=None):
    course_dict = item.to_dict()
    course_dict['website_name'] = website.name if website else ''
    course_dict['website_id'] = website.id if website else None
    profile = db.session.get(AiProfile, item.ai_profile_id) if item.ai_profile_id else None
    course_dict['ai_profile_id'] = item.ai_profile_id
    course_dict['ai_profile_name'] = profile.name if profile else ''
    return course_dict


def _enrich_course_dict(item):
    website = Website.query.filter_by(code=item.website_code).first()
    return _compose_course_dict(item, website)


def _build_joined_course_query(keyword='', website_id=None):
    query = (
        db.session.query(Course, Website)
        .select_from(Course)
        .outerjoin(Website, Course.website_code == Website.code)
    )
    if website_id:
        query = query.filter(Website.id == website_id)
    if keyword:
        kw = f'%{keyword}%'
        query = query.filter(
            db.or_(
                Course.name.like(kw),
                Course.class_id.like(kw),
                Course.website_code.like(kw),
                Course.remark.like(kw),
                Website.name.like(kw),
            )
        )
    return query.order_by(Course.id.desc())


def _validate_course_payload(data):
    err = validate_json_object_or_array(data.get('courses'), '特定课表')
    if err:
        return {'code': 400, 'message': err}, 400
    return None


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


def _parse_credit_hours(value):
    if value is None or value == '':
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    if num < 0:
        return False
    return round(num, 1)


@course_bp.route('', methods=['GET'])
def list_courses():
    page = request.args.get('page', 1, type=int)
    page_size = request.args.get('page_size', 10, type=int)
    keyword = request.args.get('keyword', '', type=str).strip()
    website_id = request.args.get('website_id', type=int)

    if website_id:
        website = Website.query.get(website_id)
        if not website:
            return {'code': 404, 'message': '网站不存在'}, 404
        if not website.code:
            return {
                'code': 200,
                'data': {'list': [], 'total': 0, 'page': page, 'page_size': page_size},
                'message': 'success',
            }

    with track_phase('build_query'):
        query = _build_joined_course_query(keyword, website_id)

    with track_phase('paginate', page=page, page_size=page_size):
        pagination = query.paginate(
            page=page, per_page=page_size, error_out=False
        )

    with track_phase('compose', items=len(pagination.items)):
        course_list = [
            _compose_course_dict(item, website)
            for item, website in pagination.items
        ]

    return {
        'code': 200,
        'data': {
            'list': course_list,
            'total': pagination.total,
            'page': page,
            'page_size': page_size,
        },
        'message': 'success',
    }


@course_bp.route('/<int:item_id>', methods=['GET'])
def get_course(item_id):
    item = Course.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '课程不存在'}, 404
    return {'code': 200, 'data': _enrich_course_dict(item), 'message': 'success'}


@course_bp.route('', methods=['POST'])
def create_course():
    data = request.get_json() or {}
    error = _validate_course_payload(data)
    if error:
        return error
    price = _parse_price(data.get('price'))
    if price is False:
        return {'code': 400, 'message': '价格须为非负整数'}, 400
    credit_hours = _parse_credit_hours(data.get('credit_hours'))
    if credit_hours is False:
        return {'code': 400, 'message': '学时须为非负数'}, 400
    ai_profile_id = data.get('ai_profile_id') or None
    if ai_profile_id and not db.session.get(AiProfile, ai_profile_id):
        return {'code': 400, 'message': 'AI 配置不存在'}, 400
    item = Course(
        name=data.get('name', ''),
        class_id=data.get('class_id'),
        website_code=data.get('website_code'),
        courses=data.get('courses'),
        ai_profile_id=ai_profile_id,
        price=price,
        credit_hours=credit_hours,
        remark=data.get('remark'),
    )
    db.session.add(item)
    db.session.commit()
    return {'code': 200, 'data': _enrich_course_dict(item), 'message': '创建成功'}


@course_bp.route('/<int:item_id>', methods=['PUT'])
def update_course(item_id):
    item = Course.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '课程不存在'}, 404

    data = request.get_json() or {}
    if 'courses' in data:
        error = _validate_course_payload(data)
        if error:
            return error
    if 'name' in data:
        item.name = data['name']
    if 'class_id' in data:
        item.class_id = data['class_id']
    if 'website_code' in data:
        item.website_code = data['website_code']
    if 'courses' in data:
        item.courses = data['courses']
    if 'ai_profile_id' in data:
        ai_profile_id = data.get('ai_profile_id') or None
        if ai_profile_id and not db.session.get(AiProfile, ai_profile_id):
            return {'code': 400, 'message': 'AI 配置不存在'}, 400
        item.ai_profile_id = ai_profile_id
    if 'price' in data:
        price = _parse_price(data.get('price'))
        if price is False:
            return {'code': 400, 'message': '价格须为非负整数'}, 400
        item.price = price
    if 'credit_hours' in data:
        credit_hours = _parse_credit_hours(data.get('credit_hours'))
        if credit_hours is False:
            return {'code': 400, 'message': '学时须为非负数'}, 400
        item.credit_hours = credit_hours
    if 'remark' in data:
        item.remark = data['remark']

    db.session.commit()
    return {'code': 200, 'data': _enrich_course_dict(item), 'message': '更新成功'}


@course_bp.route('/<int:item_id>', methods=['DELETE'])
def delete_course(item_id):
    item = Course.query.get(item_id)
    if not item:
        return {'code': 404, 'message': '课程不存在'}, 404

    db.session.delete(item)
    db.session.commit()
    return {'code': 200, 'message': '删除成功'}
