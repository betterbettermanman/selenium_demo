"""GYJS 广元专技培训：计划 ID、课表完成判定与执行器注册。"""
import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.runners.gyjs_runner import (
    parse_plan_id,
    row_is_done,
    summarize_lesson_rows,
)
from services.task_runner import _runner_registry

import services.runners  # noqa: F401


class GyjsPlanIdTest(unittest.TestCase):
    def test_plain_plan_id(self):
        self.assertEqual(parse_plan_id('2025040811333128902'), '2025040811333128902')

    def test_plan_url(self):
        url = (
            'https://www.gysjxjy.com/studentmanage/mytrainingDetail12.asp'
            '?PlanID=394e9f98-0732-4797-b286-331cfb30a85e&PUserID=1'
        )
        self.assertEqual(parse_plan_id(url), '394e9f98-0732-4797-b286-331cfb30a85e')

    def test_empty_rejected(self):
        with self.assertRaises(RuntimeError):
            parse_plan_id('  ')

    def test_url_without_plan_rejected(self):
        with self.assertRaises(RuntimeError):
            parse_plan_id('https://www.gysjxjy.com/index.asp')

    def test_runner_registered(self):
        self.assertIn('GYJS', _runner_registry)
        self.assertNotEqual(_runner_registry['GYJS'], _runner_registry['GYGX'])


class GyjsLessonProgressTest(unittest.TestCase):
    def test_done_by_marker_or_site_threshold(self):
        self.assertTrue(row_is_done('课件A 已完成'))
        self.assertTrue(row_is_done('学习进度 90%'))
        self.assertTrue(row_is_done('100%'))
        self.assertFalse(row_is_done('学习进度 89%'))
        self.assertFalse(row_is_done('进入学习'))

    def test_summarize(self):
        rows = ['课件A 100%', '课件B 40% 进入学习', '', '课件C 已学完']
        self.assertEqual(summarize_lesson_rows(rows), (2, 3))


if __name__ == '__main__':
    unittest.main()
