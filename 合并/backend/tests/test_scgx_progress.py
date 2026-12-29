"""SCGX 四川公需：学员端页面与小节进度判定。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.runners.scgx_runner import (
    classify_exam_question,
    decide_target_action,
    exam_fail_limit_reached,
    is_student_portal,
    lesson_percent_done,
    mark_course_item_done,
    parse_need_exam,
    pick_exam_link_index,
    require_exam_ai_profile,
)


class ScgxPageGuardTest(unittest.TestCase):
    def test_student_portal_is_not_player(self):
        self.assertTrue(is_student_portal('https://www.sedu.net/student/#/our-course'))
        self.assertTrue(is_student_portal('https://www.sedu.net/student/#/gxkm-detail?id=1'))
        self.assertFalse(is_student_portal('https://study.example.com/#/play'))
        self.assertFalse(is_student_portal(''))

    def test_lesson_percent_done(self):
        self.assertFalse(lesson_percent_done('学习进度：1.421%'))
        self.assertFalse(lesson_percent_done('学习进度：0%'))
        self.assertTrue(lesson_percent_done('学习进度：100%'))
        self.assertTrue(lesson_percent_done('学习进度：100.00%'))
        self.assertFalse(lesson_percent_done('去学习'))


class ScgxNeedExamParseTest(unittest.TestCase):
    def test_missing_and_false_values_do_not_need_exam(self):
        for value in (None, '', False, 0, '0', 'false', 'no', 'off', 'maybe'):
            self.assertFalse(parse_need_exam(value), value)

    def test_true_values_need_exam(self):
        for value in (True, 1, '1', 'true', 'TRUE', 'yes', 'on'):
            self.assertTrue(parse_need_exam(value), value)


class ScgxTargetActionTest(unittest.TestCase):
    def test_no_exam_done_when_site_finished_or_waiting_exam(self):
        self.assertEqual(decide_target_action(need_exam=False, process='100.00%', status='待学习'), 'done')
        self.assertEqual(decide_target_action(need_exam=False, process='80%', status='待考试'), 'done')
        self.assertEqual(decide_target_action(need_exam=False, process='10%', status='待发证'), 'done')
        self.assertEqual(decide_target_action(need_exam=False, process='10%', status='已完成'), 'done')

    def test_no_exam_still_studies_when_unfinished(self):
        self.assertEqual(decide_target_action(need_exam=False, process='35%', status='待学习'), 'study')

    def test_need_exam_does_not_finish_on_video_or_waiting_exam(self):
        self.assertEqual(decide_target_action(need_exam=True, process='100.00%', status='待学习'), 'wait')
        self.assertEqual(decide_target_action(need_exam=True, process='100.00%', status='待考试'), 'exam')
        self.assertEqual(decide_target_action(need_exam=True, process='80%', status='待考试'), 'exam')

    def test_need_exam_done_only_after_certificate_or_completed(self):
        self.assertEqual(decide_target_action(need_exam=True, process='100.00%', status='待发证'), 'done')
        self.assertEqual(decide_target_action(need_exam=True, process='100.00%', status='已完成'), 'done')

    def test_need_exam_studies_when_unfinished(self):
        self.assertEqual(decide_target_action(need_exam=True, process='20%', status='学习中'), 'study')


class ScgxMarkDonePreserveTest(unittest.TestCase):
    def test_mark_done_keeps_need_exam(self):
        item = {'targetId': 'yyy', 'name': '另一门需要考试的课', 'status': '0', 'needExam': True}
        updated, changed = mark_course_item_done(item, target_id='yyy', name='另一门需要考试的课')
        self.assertTrue(changed)
        self.assertEqual(updated['status'], '1')
        self.assertTrue(updated['needExam'])
        self.assertEqual(updated['targetId'], 'yyy')


class ScgxExamAiProfileTest(unittest.TestCase):
    def test_skip_when_exam_not_needed(self):
        require_exam_ai_profile(need_exam=False, course=None, profile=None)

    def test_fail_when_course_has_no_profile(self):
        course = SimpleNamespace(ai_profile_id=None)
        with self.assertRaises(RuntimeError) as ctx:
            require_exam_ai_profile(need_exam=True, course=course, profile=None)
        self.assertIn('AI 测验配置', str(ctx.exception))

    def test_fail_when_profile_disabled(self):
        course = SimpleNamespace(ai_profile_id=3)
        profile = SimpleNamespace(enabled='0')
        with self.assertRaises(RuntimeError):
            require_exam_ai_profile(need_exam=True, course=course, profile=profile)

    def test_pass_when_profile_enabled(self):
        course = SimpleNamespace(ai_profile_id=3)
        profile = SimpleNamespace(enabled='1')
        require_exam_ai_profile(need_exam=True, course=course, profile=profile)


class ScgxExamHelperTest(unittest.TestCase):
    def test_pick_exam_link_by_text_then_third_link(self):
        self.assertEqual(pick_exam_link_index(['去学习', '详情', '去考试']), 2)
        self.assertEqual(pick_exam_link_index(['学习', '考试']), 1)
        self.assertEqual(pick_exam_link_index(['去学习', '详情', '证书']), 2)
        self.assertIsNone(pick_exam_link_index(['去学习']))

    def test_classify_question_types(self):
        self.assertEqual(classify_exam_question(has_checkbox=True, option_texts=['A', 'B']), 'multiple')
        self.assertEqual(classify_exam_question(has_checkbox=False, option_texts=['正确', '错误']), 'judge')
        self.assertEqual(classify_exam_question(has_checkbox=False, option_texts=['A. 甲', 'B. 乙', 'C. 丙']), 'single')
        self.assertEqual(
            classify_exam_question(
                has_checkbox=False,
                option_texts=['A、AI只能用于特定领域', 'B、可以跨领域应用', 'C、只能用于图像', 'D、只能用于语音'],
            ),
            'single',
        )

    def test_fail_limit_is_two(self):
        self.assertFalse(exam_fail_limit_reached(1))
        self.assertTrue(exam_fail_limit_reached(2))


if __name__ == '__main__':
    unittest.main()
