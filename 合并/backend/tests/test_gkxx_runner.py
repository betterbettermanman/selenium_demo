"""GKXX 国家开放大学：注册表与课程 ID 解析。"""
import sys
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.runners.gkxx_runner import (
    geetest_banned,
    parse_course_id,
    pending_quizzes,
    pending_videos,
)
from services.task_runner import _runner_registry

import services.runners  # noqa: F401


class GkxxCourseIdParseTest(unittest.TestCase):
    def test_numeric_id(self):
        self.assertEqual(parse_course_id('60000040841'), '60000040841')

    def test_course_url(self):
        self.assertEqual(
            parse_course_id('https://lms.ouchn.cn/course/60000040841/ng#/'),
            '60000040841',
        )

    def test_encoded_course_url(self):
        self.assertEqual(
            parse_course_id('https://lms.ouchn.cn/course/60000040841/learning-activity/full-screen%23/1'),
            '60000040841',
        )

    def test_empty_rejected(self):
        with self.assertRaises(RuntimeError):
            parse_course_id('')

    def test_unknown_rejected(self):
        with self.assertRaises(RuntimeError):
            parse_course_id('国家开放大学学习指南')

    def test_runner_registered(self):
        self.assertIn('GKXX', _runner_registry)

    def test_geetest_ban_is_environment_block(self):
        self.assertTrue(geetest_banned('极验封禁\n请点击重试\nError code: 60500'))
        self.assertFalse(geetest_banned('请输入登录密码'))


class GkxxPendingQuizzesTest(unittest.TestCase):
    def test_deduplicates_and_keeps_completed_for_collection(self):
        items = [
            {'id': '10', 'title': '专题一', 'complete': True},
            {'id': '10', 'title': '重复', 'complete': False},
            {'id': '11', 'title': '专题二', 'complete': False},
            {'id': '', 'title': '无编号'},
        ]
        self.assertEqual(pending_quizzes(items), [
            {'id': '10', 'title': '专题一', 'complete': True},
            {'id': '11', 'title': '专题二', 'complete': False},
        ])


class GkxxPendingVideosTest(unittest.TestCase):
    def test_skip_completed_and_invalid(self):
        items = [
            {'id': '11', 'title': '已看', 'complete': True},
            {'id': '22', 'title': '未看', 'complete': False},
            {'id': '', 'title': '无编号', 'complete': False},
            {'id': 'abc', 'title': '坏编号', 'complete': False},
        ]
        self.assertEqual(pending_videos(items), [{'id': '22', 'title': '未看'}])

    def test_blank_title_uses_id(self):
        self.assertEqual(pending_videos([{'id': '33', 'title': '  ', 'complete': False}]), [
            {'id': '33', 'title': '33'},
        ])
