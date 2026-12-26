"""
四川公需课程学习（SCGX）任务执行器

网站编码：SCGX
站点：https://www.sedu.net/student/#/login
参考：selenium_demo/四川省继续教育网/main.py

范围：自动登录 + 按 task.courses 配置播放目标课；needExam=true 时视频学完后自动考试。
登录态：localStorage STUDENT-TOKEN。

课表配置示例（task.courses）：
[
  {"targetId": "xxx", "name": "构建“1+4+N”培育体系，助力教师成长", "status": "0", "needExam": false},
  {"targetId": "yyy", "name": "另一门需要考试的课", "status": "0", "needExam": true}
]
status: "1"=已完成，其它=未完成。needExam 缺省为不考试；要考试的课须等站点变为待发证/已完成才回写 status=1。
"""
import base64
import os
import re
import threading
import time

from services.runners.selenium_runner import SeleniumTaskRunner
from services.task_runner import register_runner, update_task_fields

SCGX_LOGIN_URL = 'https://www.sedu.net/student/#/login'
SCGX_CENTER_URL = 'https://www.sedu.net/student/#/center'
SCGX_OUR_COURSE_URL = 'https://www.sedu.net/student/#/our-course'
SCGX_BASE_URL = 'https://www.sedu.net/student/'
# 学员端课表、公需详情都在这个站点；真正播放页是详情里「去学习」新开的 pcStudyUrl
SCGX_STUDENT_PORTAL = 'sedu.net/student'
SCGX_DONE_PAGE_KEYWORDS = ('已学完', '学习完成', '已完成学习')
NEED_EXAM_TRUE_VALUES = {'1', 'true', 'yes', 'on'}
SCGX_NO_EXAM_DONE_STATUSES = ('待考试', '待发证', '已完成')
SCGX_EXAM_DONE_STATUSES = ('待发证', '已完成')
EXAM_FAIL_LIMIT = 2
EXAM_MAX_QUESTIONS = 200
JUDGE_OPTION_TOKENS = {'正确', '错误', '对', '错'}


def lesson_percent_done(progress_text: str) -> bool:
    """小节进度文案达到 100% 视为该小节已完成。"""
    match = re.search(r'(\d+(?:\.\d+)?)\s*%', progress_text or '')
    if not match:
        return False
    return float(match.group(1)) >= 100


def is_student_portal(url: str) -> bool:
    return SCGX_STUDENT_PORTAL in (url or '')


def parse_need_exam(value) -> bool:
    """课表 needExam：仅明确真值视为需要考试，缺省为不考试。"""
    if value is True or value == 1:
        return True
    return str(value or '').strip().lower() in NEED_EXAM_TRUE_VALUES


def decide_target_action(*, need_exam: bool, process: str, status: str) -> str:
    """根据是否考试、站点进度和状态，决定 done / exam / study / wait。"""
    process = (process or '').strip()
    status = (status or '').strip()
    if not need_exam:
        if process == '100.00%' or status in SCGX_NO_EXAM_DONE_STATUSES:
            return 'done'
        return 'study'
    if status in SCGX_EXAM_DONE_STATUSES:
        return 'done'
    if status == '待考试':
        return 'exam'
    if process == '100.00%':
        return 'wait'
    return 'study'


def mark_course_item_done(item: dict, *, target_id: str, name: str) -> tuple[dict, bool]:
    """匹配目标课后把 status 置为 1，并保留 needExam 等原字段。"""
    item_id = str(item.get('targetId') or item.get('id') or '').strip()
    item_name = str(item.get('name') or item.get('title') or '').strip()
    matched = False
    if target_id and item_id and item_id == target_id:
        matched = True
    elif name and item_name and (name in item_name or item_name in name):
        matched = True
    if matched and str(item.get('status', '0')) != '1':
        return {**item, 'status': '1'}, True
    return item, False


def require_exam_ai_profile(*, need_exam: bool, course, profile) -> None:
    """需要考试时，课程必须绑定已启用的 AI 测验配置。"""
    if not need_exam:
        return
    if not course or not getattr(course, 'ai_profile_id', None):
        raise RuntimeError('存在需要考试的目标课，但课程未绑定 AI 测验配置')
    if not profile or str(getattr(profile, 'enabled', '0')) != '1':
        raise RuntimeError('存在需要考试的目标课，但课程未绑定启用的 AI 测验配置')


def pick_exam_link_index(link_texts: list[str]) -> int | None:
    """优先按文字找考试入口，找不到则回退到第 3 个链接。"""
    texts = list(link_texts or [])
    for index, text in enumerate(texts):
        if '考试' in (text or ''):
            return index
    if len(texts) >= 3:
        return 2
    return None


def classify_exam_question(*, has_checkbox: bool, option_texts: list[str]) -> str:
    """按页面控件判断题型：multiple / judge / single。"""
    if has_checkbox:
        return 'multiple'
    texts = [(text or '').strip() for text in option_texts or [] if (text or '').strip()]
    stripped = {re.sub(r'^[A-FＡ-Ｆ][\.、．\s]*', '', text) for text in texts}
    if stripped and stripped <= JUDGE_OPTION_TOKENS:
        return 'judge'
    if len(texts) == 2 and any(token in ''.join(texts) for token in ('正确', '错误')):
        return 'judge'
    return 'single'


def exam_fail_limit_reached(count: int) -> bool:
    return int(count or 0) >= EXAM_FAIL_LIMIT


@register_runner('SCGX')
class ScgxTaskRunner(SeleniumTaskRunner):
    """四川省继续教育网（sedu.net）学员端执行器。"""

    def __init__(self, task, website):
        super().__init__(task, website)
        self.list_window = None
        self._open_home_lock = threading.Lock()
        self._last_list_refresh = 0
        self._spa_booted = False
        self.current_target_id = ''
        self.current_target_name = ''
        self.current_need_exam = False
        self.ai_profile = None
        self.ai_answer_service = None
        self._exam_failed_counts: dict[str, int] = {}
        self._exam_in_progress = False

    def run_main(self):
        self._log_info(
            '开始任务 id=%s user=%s headless=%s',
            self.task.id, self.task.username, self.task.is_head,
        )
        try:
            self._prepare_exam_ai()
            self._init_browser(window_size=(1920, 1080))
            self._ensure_logged_in(max_rounds=8)
            self._open_home()
            if not self.is_complete:
                self._start_monitor_thread(self._check_course_success)
                self._wait_until_complete()
            self._sync_task_status()
        except Exception:
            self._log_exception('任务 id=%s 执行失败', self.task.id)
            self._handle_run_exception()
            raise
        finally:
            self._finalize_run()

    def _prepare_exam_ai(self):
        need_exam = any(course.get('needExam') for course in self._get_course_configs())
        if not need_exam:
            return
        from models.ai_profile import AiProfile
        from models.course import Course
        from services.ai_answer_service import AiAnswerService

        course = Course.query.filter_by(
            website_code=self.website.code, class_id=self.task.class_id
        ).first()
        profile_id = getattr(course, 'ai_profile_id', None) if course else None
        profile = AiProfile.query.get(profile_id) if profile_id else None
        require_exam_ai_profile(need_exam=True, course=course, profile=profile)
        self.ai_profile = profile
        self.ai_answer_service = AiAnswerService(profile, enabled=True)
        self._log_info(
            '已加载考试 AI 配置 profile=%s model=%s',
            profile.name, profile.model,
        )

    # ------------------------------------------------------------------ login
    def _is_logged_in(self) -> bool:
        """
        登录态以学员端（sedu.net/student）窗口的 localStorage.STUDENT-TOKEN 为准。
        学习页常是新开窗口/不同域名，当前窗口读不到 token，不能据此判失效。
        """
        return bool(self._get_student_token())

    def _get_student_token(self) -> str | None:
        if not self.driver:
            return None

        current = None
        try:
            current = self.driver.current_window_handle
        except Exception:
            pass

        try:
            # 优先当前页（若已在学员端）
            try:
                if 'sedu.net/student' in (self.driver.current_url or ''):
                    token = self._get_local_storage('STUDENT-TOKEN')
                    if token:
                        return token
            except Exception:
                pass

            # 再查列表页窗口
            handles = list(self.driver.window_handles)
            ordered = []
            if self.list_window and self.list_window in handles:
                ordered.append(self.list_window)
            ordered.extend(h for h in handles if h not in ordered)

            for handle in ordered:
                try:
                    self.driver.switch_to.window(handle)
                    if 'sedu.net/student' not in (self.driver.current_url or ''):
                        continue
                    token = self._get_local_storage('STUDENT-TOKEN')
                    if token:
                        return token
                except Exception:
                    continue
            return None
        finally:
            if current:
                try:
                    if current in self.driver.window_handles:
                        self.driver.switch_to.window(current)
                except Exception:
                    pass

    def _boot_spa(self):
        """先加载学员端壳页面，避免直接打开 #/xxx 出现白屏。"""
        if self._spa_booted:
            return
        self._log_info('预加载 SPA 壳页 %s', SCGX_BASE_URL)
        self._driver_get(SCGX_BASE_URL, label='SPA壳页')
        time.sleep(3)
        try:
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.support.wait import WebDriverWait

            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, '#app, body'))
            )
        except Exception:
            self._log_warning('等待 SPA 根节点超时，继续尝试')
        self._spa_booted = True

    def _open_spa_route(self, hash_url: str, *, label: str = 'SPA页面', refresh_on_blank: bool = True):
        """
        打开 hash 路由页面。
        sedu 学员端直接 get #/login 经常白屏，需先 boot 再切 hash；仍白屏则 refresh。
        """
        self._boot_spa()

        # 已在同 origin 时用改 hash，比再次完整 get 更稳
        try:
            current = self.driver.current_url or ''
            if 'sedu.net/student' in current:
                hash_part = ''
                if '#' in hash_url:
                    hash_part = hash_url.split('#', 1)[1]
                    if not hash_part.startswith('/'):
                        hash_part = '/' + hash_part
                    hash_part = '#' + hash_part
                else:
                    hash_part = '#/'
                self._log_info('切换 SPA 路由 %s -> %s', label, hash_part)
                self.driver.execute_script('window.location.hash = arguments[0];', hash_part)
                time.sleep(2)
            else:
                self._driver_get(hash_url, label=label)
                time.sleep(2)
        except Exception:
            self._driver_get(hash_url, label=label)
            time.sleep(2)

        if refresh_on_blank and self._is_spa_blank():
            self._log_warning('%s 疑似白屏，执行刷新', label)
            try:
                self.driver.refresh()
            except Exception:
                self._driver_get(hash_url, label=f'{label}-刷新')
            time.sleep(3)

    def _is_spa_blank(self) -> bool:
        """粗判 SPA 是否白屏（几乎无可见交互元素）。"""
        try:
            from selenium.webdriver.common.by import By

            body = self.driver.find_element(By.TAG_NAME, 'body')
            text = (body.text or '').strip()
            inputs = self.driver.find_elements(By.CSS_SELECTOR, 'input, button, .el-button, .el-table')
            # 白屏时通常几乎没有文本，也没有表单/表格
            if len(text) < 8 and len(inputs) == 0:
                return True
            # app 根节点存在但子节点为空
            apps = self.driver.find_elements(By.ID, 'app')
            if apps:
                html = (apps[0].get_attribute('innerHTML') or '').strip()
                if len(html) < 20:
                    return True
            return False
        except Exception:
            return True

    def _ensure_logged_in(self, max_rounds: int = 8, *, before_check=None, on_success=None):
        """已登录则直接返回，避免从学习页误跳回个人中心。"""
        if not self._spa_booted:
            try:
                self._boot_spa()
            except Exception:
                pass

        if self._is_logged_in():
            self._log_info('学员端已登录，跳过登录流程')
            if on_success:
                on_success()
            return

        super()._ensure_logged_in(
            max_rounds=max_rounds,
            before_check=before_check,
            on_success=on_success,
        )

    def _wait_login_form(self, timeout: int = 20):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.wait import WebDriverWait

        return WebDriverWait(self.driver, timeout).until(
            EC.element_to_be_clickable(
                (By.XPATH, "//input[@placeholder='请输入身份证号/手机号/单位账号']")
            )
        )

    def _auto_login(self):
        from selenium.common import ElementNotInteractableException, TimeoutException
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.wait import WebDriverWait

        self._log_info('打开登录页 %s', SCGX_LOGIN_URL)
        self._open_spa_route(SCGX_LOGIN_URL, label='登录页')

        try:
            try:
                username_input = self._wait_login_form(timeout=12)
            except TimeoutException:
                self._log_warning('登录表单未出现，刷新后重试')
                self.driver.refresh()
                time.sleep(3)
                if self._is_spa_blank():
                    self._spa_booted = False
                    self._open_spa_route(SCGX_LOGIN_URL, label='登录页-重建')
                username_input = self._wait_login_form(timeout=20)

            username_input.clear()
            username_input.send_keys(self.task.username)

            password_input = WebDriverWait(self.driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, "//input[@placeholder='请输入密码']"))
            )
            password_input.clear()
            password_input.send_keys(self.task.password)

            captcha_input = WebDriverWait(self.driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, '//input[@placeholder="请输入验证码"]'))
            )
            captcha_input.clear()
            captcha_input.send_keys(self._recognize_image_captcha())

            login_buttons = self.driver.find_elements(By.XPATH, "//button[span='登录']")
            if not login_buttons:
                login_buttons = self.driver.find_elements(
                    By.XPATH, "//button[.//span[normalize-space()='登录'] or normalize-space()='登录']"
                )
            if not login_buttons:
                raise TimeoutException('未找到登录按钮')
            # 参考脚本取第 2 个「登录」按钮；不足则点最后一个
            btn = login_buttons[1] if len(login_buttons) > 1 else login_buttons[-1]
            btn.click()
            time.sleep(3)
            self._log_info('登录表单已提交 user=%s', self.task.username)
        except (TimeoutException, ElementNotInteractableException):
            self._log_exception('登录失败')
            raise

    def _recognize_image_captcha(self) -> str:
        """识别登录页 base64 验证码图片。"""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.wait import WebDriverWait

        try:
            img = None
            for xpath in (
                '//input[@placeholder="请输入验证码"]/ancestor::div[contains(@class,"el-input")]/following::img[1]',
                '//img[contains(@src,"data:image")]',
                '//img[@alt="验证码"]',
            ):
                els = self.driver.find_elements(By.XPATH, xpath)
                for el in els:
                    src = el.get_attribute('src') or ''
                    if src.startswith('data:image') or '验证码' in (el.get_attribute('alt') or ''):
                        img = el
                        break
                if img is not None:
                    break
            if img is None:
                img = WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.TAG_NAME, 'img'))
                )

            src = img.get_attribute('src') or ''
            if src.startswith('data:image'):
                match = re.match(r'data:(image/.+?);base64,(.*)', src)
                if not match:
                    return ''
                os.makedirs('png', exist_ok=True)
                save_path = os.path.join('png', f'scgx_{self.task.username}.png')
                with open(save_path, 'wb') as f:
                    f.write(base64.b64decode(match.group(2)))
                try:
                    import ddddocr
                    ocr = ddddocr.DdddOcr()
                    with open(save_path, 'rb') as f:
                        return ocr.classification(f.read())
                except ImportError:
                    self._log_warning('未安装 ddddocr，跳过验证码识别')
                    return ''
                except Exception:
                    self._log_exception('验证码识别失败')
                    return ''

            return self._recognize_captcha_screenshot(img, f'scgx_{self.task.username}.png')
        except Exception:
            self._log_exception('获取验证码失败')
            return ''

    # --------------------------------------------------------------- courses
    def _get_course_configs(self) -> list[dict]:
        """从 task.courses 读取目标课：targetId / name / status。"""
        result = []
        for item in self._parse_course_items(self.task.courses):
            if isinstance(item, dict):
                target_id = str(item.get('targetId') or item.get('id') or '').strip()
                name = str(item.get('name') or item.get('title') or '').strip()
                if not target_id and not name:
                    continue
                result.append({
                    'targetId': target_id,
                    'name': name,
                    'status': str(item.get('status', '0')),
                    'needExam': parse_need_exam(item.get('needExam')),
                })
            elif isinstance(item, str) and item.strip():
                result.append({
                    'targetId': '',
                    'name': item.strip(),
                    'status': '0',
                    'needExam': False,
                })
        return result

    def _get_current_target(self) -> dict | None:
        """返回下一门未完成目标课（status != '1'）。"""
        for course in self._get_course_configs():
            if course.get('status') != '1':
                return course
        return None

    def _sync_courses_progress(self, courses=None):
        items = courses if courses is not None else self._get_course_configs()
        if not items:
            return
        total = len(items)
        done = sum(1 for c in items if str(c.get('status', '0')) == '1')
        self._update_task_progress(f'{done}/{total}')

    def _mark_target_done(self, target_id: str = '', name: str = ''):
        """将课表中对应 targetId/name 的 status 置为 1，并刷新 progress。"""
        raw_items = self._parse_course_items(self.task.courses)
        if not raw_items:
            return

        target_id = (target_id or self.current_target_id or '').strip()
        name = (name or self.current_target_name or '').strip()
        updated = []
        changed = False
        for item in raw_items:
            if not isinstance(item, dict):
                updated.append(item)
                continue
            item, item_changed = mark_course_item_done(item, target_id=target_id, name=name)
            if item_changed:
                changed = True
                self._log_info(
                    '已更新课表播放状态 targetId=%s name=%s -> 1',
                    item.get('targetId') or item.get('id'),
                    item.get('name') or item.get('title'),
                )
            updated.append(item)

        if changed:
            update_task_fields(self.task, courses=updated)
            self._sync_courses_progress(self._get_course_configs())

    def _row_matches_target(self, row_name: str, target: dict | None) -> bool:
        if not target:
            return True
        row_name = (row_name or '').replace('\n', ' ').strip()
        name = (target.get('name') or '').strip()
        target_id = (target.get('targetId') or '').strip()
        if name and (name in row_name or row_name in name):
            return True
        if target_id and target_id in row_name:
            return True
        return False

    def _open_our_course_page(self):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.wait import WebDriverWait

        self._open_spa_route(SCGX_OUR_COURSE_URL, label='我的课程')
        time.sleep(1)
        try:
            menu = self.driver.find_element(By.XPATH, "//div//*[@*='/our-course']")
            menu.click()
            time.sleep(1)
        except Exception:
            pass

        try:
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CLASS_NAME, 'el-table__body-wrapper'))
            )
        except Exception:
            self._log_warning('课表未出现，刷新我的课程页')
            self.driver.refresh()
            time.sleep(3)
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CLASS_NAME, 'el-table__body-wrapper'))
            )
        self.list_window = self.driver.current_window_handle

    def _read_course_row(self, tr):
        from selenium.webdriver.common.by import By

        tds = tr.find_elements(By.TAG_NAME, 'td')
        if len(tds) < 8:
            return None
        name = ''
        status = ''
        process = ''
        try:
            name = (tds[1].find_element(By.TAG_NAME, 'div').text or '').strip()
            status = (tds[6].find_element(By.TAG_NAME, 'div').text or '').strip()
            process = (tds[4].find_element(By.TAG_NAME, 'div').text or '').strip()
        except Exception:
            try:
                status = (tds[6].text or '').strip()
                name = (tds[1].text or '').strip() if len(tds) > 1 else ''
                process = (tds[4].text or '').strip() if len(tds) > 4 else ''
            except Exception:
                return None
        return {
            'name': name,
            'status': status,
            'process': process,
            'links': tds[7].find_elements(By.TAG_NAME, 'a'),
        }

    def _find_pending_study_link(self, target: dict | None = None):
        """
        返回 (action, 课程名, 链接, 站点进度, 站点状态) 或 None。
        action 为 study / exam。若传入 target，只匹配 targetId/name 对应行。
        """
        from selenium.webdriver.common.by import By

        table = self.driver.find_element(By.CLASS_NAME, 'el-table__body-wrapper')
        need_exam = bool((target or {}).get('needExam'))
        for tr in table.find_elements(By.TAG_NAME, 'tr'):
            row = self._read_course_row(tr)
            if not row:
                continue
            name = row['name']
            status = row['status']
            process = row['process']
            a_tags = row['links']

            self._log_info('课表行: %s | 进度=%s | 状态=%s', name.replace('\n', ' / '), process, status)

            if not self._row_matches_target(name, target):
                continue

            action = decide_target_action(need_exam=need_exam, process=process, status=status)
            if action == 'done':
                self._log_info('目标课站点已完成: %s', name.replace('\n', ' / '))
                if target:
                    self._mark_target_done(target.get('targetId', ''), target.get('name', ''))
                return None
            if action == 'wait':
                self._log_info('目标课视频已完成，等待站点进入待考试: %s', name.replace('\n', ' / '))
                return None
            if action == 'exam':
                link_texts = [(a.text or '').strip() for a in a_tags]
                self._log_info('考试入口链接: %s', link_texts)
                link_index = pick_exam_link_index(link_texts)
                if link_index is None or link_index >= len(a_tags):
                    self._log_warning('未找到考试入口: %s | links=%s', name.replace('\n', ' / '), link_texts)
                    self._record_exam_failure(target, '未找到考试入口')
                    return None
                return 'exam', name, a_tags[link_index], process, status

            if not a_tags:
                continue
            return 'study', name, a_tags[0], process, status
        return None

    def _open_home(self):
        if self.is_complete or self._stopped:
            return
        if not self._open_home_lock.acquire(blocking=False):
            self._log_info('已有打开课程流程在执行，跳过')
            return
        try:
            self._open_home_locked()
        except Exception:
            self._log_exception('打开课程或考试流程失败')
            self.is_running = False
            raise
        finally:
            self._open_home_lock.release()

    def _open_home_locked(self):
        self._log_info('打开我的课程')
        if not self._is_logged_in():
            self._ensure_logged_in(max_rounds=5)

        try:
            handles = list(self.driver.window_handles)
            if self.list_window and self.list_window in handles:
                for h in handles:
                    if h != self.list_window:
                        self.driver.switch_to.window(h)
                        self.driver.close()
                self.driver.switch_to.window(self.list_window)
        except Exception:
            pass

        self._open_our_course_page()
        self._sync_courses_progress()

        configs = self._get_course_configs()
        action = course_name = link = process = status = None
        target = None

        # 可能连续遇到「站点已学完」的目标课，需循环标记并找下一门
        for _ in range(30):
            configs = self._get_course_configs()
            target = self._get_current_target() if configs else None

            if configs and target is None:
                self._log_info('配置课表已全部完成，标记任务完成')
                self._mark_course_complete()
                return

            if target:
                self._log_info(
                    '当前目标课 targetId=%s name=%s needExam=%s',
                    target.get('targetId'), target.get('name'), target.get('needExam'),
                )

            found = self._find_pending_study_link(target)
            if found is not None:
                action, course_name, link, process, status = found
                break

            if not configs:
                self._log_info('无待学习课程，标记任务完成')
                self._mark_course_complete()
                return

            nxt = self._get_current_target()
            if nxt is None:
                self._log_info('配置课表已全部完成，标记任务完成')
                self._mark_course_complete()
                return
            # 刚把当前目标标完成，继续找下一门
            if target and (
                nxt.get('targetId') != target.get('targetId')
                or nxt.get('name') != target.get('name')
            ):
                continue
            if nxt.get('needExam'):
                self._log_info(
                    '目标课尚未达到可完成状态，稍后重试 targetId=%s name=%s',
                    nxt.get('targetId'), nxt.get('name'),
                )
                return
            self._log_warning(
                '未在课表中找到可播放的目标课 targetId=%s name=%s',
                nxt.get('targetId'), nxt.get('name'),
            )
            return
        else:
            return

        self.current_target_id = (target or {}).get('targetId', '') if target else ''
        self.current_target_name = (target or {}).get('name', '') if target else course_name
        self.current_need_exam = bool((target or {}).get('needExam'))
        if action == 'exam':
            self._log_info(
                '进入考试: %s | 进度=%s | 状态=%s | targetId=%s',
                course_name.replace('\n', ' / '), process, status, self.current_target_id,
            )
            self._take_exam(link, course_name, target)
            return
        self._log_info(
            '进入课程: %s | 进度=%s | 状态=%s | targetId=%s',
            course_name.replace('\n', ' / '), process, status, self.current_target_id,
        )
        before = set(self.driver.window_handles)
        try:
            link.click()
        except Exception:
            self.driver.execute_script('arguments[0].click();', link)
        time.sleep(3)

        after = set(self.driver.window_handles)
        new_ones = after - before
        if new_ones:
            self.driver.switch_to.window(next(iter(new_ones)))
            self._log_info('已切换到学习页 url=%s', self.driver.current_url)
        elif 'gxkm-detail' in (self.driver.current_url or ''):
            self._log_info('进入公需科目详情 url=%s', self.driver.current_url)
            self._enter_gxkm_lesson()
        else:
            self._log_info('点击去学习后仍在当前页 url=%s', self.driver.current_url)

        self._last_list_refresh = time.time()
        self._try_start_video()

    def _enter_gxkm_lesson(self) -> bool:
        """公需详情页点未完成小节的「去学习」，进入新开的播放页。"""
        from selenium.webdriver.common.by import By

        if 'gxkm-detail' not in (self.driver.current_url or ''):
            return False

        cards = self.driver.find_elements(By.CSS_SELECTOR, '.km-detail .items')
        if not cards:
            self._log_warning('公需详情未找到小节卡片')
            return False

        for card in cards:
            try:
                if not card.is_displayed():
                    continue
            except Exception:
                continue
            progress = ''
            title = ''
            try:
                progress = (card.find_element(By.CSS_SELECTOR, '.progress').text or '').strip()
            except Exception:
                progress = ''
            try:
                title = (card.find_element(By.CSS_SELECTOR, '.title').text or '').strip()
            except Exception:
                title = ''
            if lesson_percent_done(progress):
                self._log_info('小节已完成，跳过: %s | %s', title, progress)
                continue

            target = None
            for link in card.find_elements(By.TAG_NAME, 'a'):
                if '去学习' in (link.text or ''):
                    target = link
                    break
            if target is None:
                continue

            self._log_info('打开小节播放: %s | %s', title, progress)
            before = set(self.driver.window_handles)
            try:
                target.click()
            except Exception:
                self.driver.execute_script('arguments[0].click();', target)
            time.sleep(3)
            new_ones = set(self.driver.window_handles) - before
            if not new_ones:
                self._log_warning('点击去学习未打开播放页: %s', title)
                return False
            self.driver.switch_to.window(next(iter(new_ones)))
            self._log_info('已切换到播放页 url=%s', self.driver.current_url)
            return True

        self._log_info('公需详情页没有未完成小节')
        return False

    def _try_start_video(self):
        try:
            self.driver.execute_script(
                """
                const tryPlay = (v) => {
                  if (!v) return;
                  if (v.paused) { v.play().catch(() => {}); }
                };
                document.querySelectorAll('video').forEach(tryPlay);
                const btns = [...document.querySelectorAll('button, div, span, i')]
                  .filter(el => {
                    const t = (el.innerText || el.textContent || '').trim();
                    return /^(播放|继续学习|开始学习)$/.test(t);
                  });
                if (btns[0]) btns[0].click();
                """
            )
        except Exception:
            pass

    def _spawn_open_home(self):
        threading.Thread(
            target=lambda: self._run_with_context(self._open_home),
            daemon=True,
            name=f'scgx-open-home-{self.task.id}',
        ).start()

    def _on_current_course_finished(self):
        """当前课播放完成：不考试则回写 status；要考试则回课表确认状态。"""
        if self.current_need_exam:
            self._log_info(
                '目标课视频已完成，等待考试 targetId=%s name=%s',
                self.current_target_id, self.current_target_name,
            )
            self._spawn_open_home()
            return
        self._mark_target_done(self.current_target_id, self.current_target_name)
        self.current_target_id = ''
        self.current_target_name = ''
        self.current_need_exam = False
        if self._get_course_configs() and self._get_current_target() is None:
            self._log_info('全部目标课已完成')
            self._mark_course_complete()
            return
        self._spawn_open_home()

    def _check_course_success(self):
        from selenium.webdriver.common.by import By

        while not self.is_complete and self.is_running and not self._stopped:
            try:
                if not self._is_logged_in():
                    self._log_warning(
                        '学员端窗口未检测到 STUDENT-TOKEN，判定登录失效并重新登录'
                    )
                    self._ensure_logged_in(max_rounds=5)
                    self._spawn_open_home()
                    time.sleep(20)
                    continue

                if self._exam_in_progress:
                    time.sleep(5)
                    continue

                self._try_start_video()

                url = ''
                try:
                    url = self.driver.current_url or ''
                except Exception:
                    url = ''

                # 课表和公需详情都在学员端。详情页类目状态、已学小节会带「已学完」等字，
                # 不能据此把整门科目判完成。播放完成只认新开的播放页。
                if is_student_portal(url):
                    if 'gxkm-detail' in url and self._enter_gxkm_lesson():
                        self._try_start_video()
                    elif time.time() - self._last_list_refresh >= 180:
                        self._log_info('定时刷新课表')
                        self._spawn_open_home()
                    time.sleep(30)
                    continue

                page_text = ''
                try:
                    page_text = self.driver.find_element(By.TAG_NAME, 'body').text or ''
                except Exception:
                    pass

                matched = next((k for k in SCGX_DONE_PAGE_KEYWORDS if k in page_text), '')
                if matched:
                    self._log_info('检测到课程完成标记 keyword=%s url=%s', matched, url)
                    self._on_current_course_finished()
                    time.sleep(30)
                    continue

                if time.time() - self._last_list_refresh >= 180:
                    self._log_info('定时刷新课表')
                    self._spawn_open_home()
            except Exception as exc:
                self._log_error('监控异常: %s', exc)
                if '失败次数过多' in str(exc):
                    self.is_running = False
                    break
                self._spawn_open_home()

            time.sleep(30)

    # ------------------------------------------------------------------- exam
    def _exam_target_key(self, target: dict | None = None) -> str:
        target = target or {}
        return str(
            target.get('targetId')
            or self.current_target_id
            or target.get('name')
            or self.current_target_name
            or 'unknown'
        )

    def _record_exam_failure(self, target: dict | None, reason: str):
        key = self._exam_target_key(target)
        self._exam_failed_counts[key] = self._exam_failed_counts.get(key, 0) + 1
        count = self._exam_failed_counts[key]
        self._log_warning('考试失败 target=%s count=%s reason=%s', key, count, reason)
        if exam_fail_limit_reached(count):
            raise RuntimeError(f'目标课考试失败次数过多：{key}，原因：{reason}')

    def _click_element(self, element):
        try:
            element.click()
        except Exception:
            self.driver.execute_script('arguments[0].click();', element)

    def _find_clickable_by_text(self, keywords: tuple[str, ...]):
        """优先点文字完全匹配的按钮，避免点到包含该文字的大容器。"""
        try:
            element = self.driver.execute_script(
                """
                const keywords = arguments[0] || [];
                const nodes = [...document.querySelectorAll('button, .el-button, a, span')];
                const visible = (el) => !!(el && (el.offsetParent || el.getClientRects().length));
                for (const keyword of keywords) {
                  const exact = nodes.find(el => visible(el) && (el.innerText || '').trim() === keyword);
                  if (exact) return exact;
                }
                for (const keyword of keywords) {
                  const partial = nodes.find(el => {
                    const text = (el.innerText || '').trim();
                    return visible(el) && text.includes(keyword) && text.length <= keyword.length + 6;
                  });
                  if (partial) return partial;
                }
                return null;
                """,
                list(keywords),
            )
            return element
        except Exception:
            return None

    def _switch_to_new_window(self, before_handles: set[str]) -> bool:
        time.sleep(2)
        new_ones = set(self.driver.window_handles) - before_handles
        if not new_ones:
            return False
        self.driver.switch_to.window(next(iter(new_ones)))
        return True

    def _log_exam_page_snapshot(self, label: str):
        from selenium.webdriver.common.by import By

        try:
            url = self.driver.current_url
        except Exception:
            url = ''
        try:
            title = self.driver.title
        except Exception:
            title = ''
        iframes = []
        cards = []
        buttons = []
        try:
            iframes = self.driver.find_elements(By.TAG_NAME, 'iframe')
        except Exception:
            pass
        try:
            cards = self.driver.find_elements(By.CSS_SELECTOR, 'div.el-card__body')
        except Exception:
            pass
        try:
            buttons = [
                (el.text or '').strip()
                for el in self.driver.find_elements(By.CSS_SELECTOR, 'button, a, .el-button')
                if (el.text or '').strip()
            ][:20]
        except Exception:
            pass
        radio_count = checkbox_count = 0
        try:
            radio_count = len(self.driver.find_elements(By.CSS_SELECTOR, '.el-radio, input[type=radio]'))
            checkbox_count = len(self.driver.find_elements(By.CSS_SELECTOR, '.el-checkbox, input[type=checkbox]'))
        except Exception:
            pass
        card_preview = []
        for card in cards[:3]:
            try:
                card_preview.append((card.text or '').replace('\n', ' | ')[:120])
            except Exception:
                continue
        body_preview = ''
        try:
            body_preview = (self.driver.find_element(By.TAG_NAME, 'body').text or '').replace('\n', ' | ')[:400]
        except Exception:
            pass
        option_html = []
        action_texts = []
        try:
            option_html = self.driver.execute_script(
                """
                return [...document.querySelectorAll('.el-radio, .el-checkbox, .el-radio__label, label')]
                  .slice(0, 8)
                  .map(el => ({
                    tag: el.tagName,
                    cls: el.className,
                    text: (el.innerText || '').trim().slice(0, 80),
                    html: (el.outerHTML || '').slice(0, 180)
                  }));
                """
            ) or []
        except Exception:
            pass
        try:
            action_texts = self.driver.execute_script(
                """
                return [...document.querySelectorAll('button, a, .el-button, span')]
                  .map(el => (el.innerText || '').trim())
                  .filter(t => /下一题|上一题|交卷|提交|开始考试|确认/.test(t))
                  .slice(0, 10);
                """
            ) or []
        except Exception:
            pass
        self._log_info(
            '考试页快照[%s] url=%s title=%s iframes=%s cards=%s radios=%s checkboxes=%s actions=%s cardPreview=%s',
            label, url, title, len(iframes), len(cards), radio_count, checkbox_count, action_texts, card_preview,
        )

    def _visible_elements(self, css_selector: str):
        from selenium.webdriver.common.by import By

        visible = []
        for element in self.driver.find_elements(By.CSS_SELECTOR, css_selector):
            try:
                if element.is_displayed():
                    visible.append(element)
            except Exception:
                continue
        return visible

    def _extract_current_exam_question(self, index: int) -> dict:
        from selenium.webdriver.common.by import By

        # 新考试页题干在卡片里，选项在卡片外；查找空节点时不要被 implicit wait 拖住。
        self.driver.implicitly_wait(0)
        try:
            cards = self._visible_elements('div.el-card__body')
            text = (cards[0].text or '').strip() if cards else ''
            if not text:
                text = (self.driver.find_element(By.TAG_NAME, 'body').text or '').strip()
            checkboxes = self._visible_elements('.el-checkbox')
            radios = self._visible_elements('.el-radio')
            labels = self._visible_elements('.el-radio__label')
            has_checkbox = bool(checkboxes)
            if has_checkbox:
                option_els = checkboxes
            elif radios:
                option_els = radios
            else:
                option_els = labels
            option_texts = [(el.text or '').strip() for el in option_els]
            if option_els and not any(option_texts):
                option_texts = ['正确', '错误'][:len(option_els)]
            if not option_els:
                self._log_exam_page_snapshot('未找到选项')
                raise RuntimeError('考试页未找到选项')
            question_type = classify_exam_question(
                has_checkbox=has_checkbox,
                option_texts=option_texts,
            )
            return {
                'id': str(index),
                'type': 'multiple' if question_type == 'multiple' else 'single',
                'text': text,
                'options': [{'text': item} for item in option_texts],
                '_elements': option_els,
            }
        finally:
            self.driver.implicitly_wait(10)

    def _answer_current_exam_question(self, question: dict, course_name: str):
        if not self.ai_answer_service:
            raise RuntimeError('考试 AI 服务未初始化')
        payload = {key: value for key, value in question.items() if key != '_elements'}
        answers = self.ai_answer_service.analyze(
            course_name=course_name or self.current_target_name,
            quiz_title=course_name or '四川公需考试',
            questions=[payload],
        )
        if not answers:
            raise RuntimeError(f'AI 未返回第 {question["id"]} 题答案')
        indexes = answers[0].get('option_indexes') or []
        elements = question.get('_elements') or []
        clicked = False
        for index in indexes:
            if 0 <= int(index) < len(elements):
                self._click_element(elements[int(index)])
                clicked = True
                time.sleep(0.3)
        if not clicked:
            raise RuntimeError(f'第 {question["id"]} 题没有可点击的答案选项')
        checked = self.driver.execute_script(
            """
            return document.querySelectorAll('.el-radio.is-checked, .el-checkbox.is-checked, input[type=radio]:checked, input[type=checkbox]:checked').length;
            """
        )
        if not checked:
            raise RuntimeError(f'第 {question["id"]} 题点击后未选中任何选项')

    def _is_disabled_element(self, element) -> bool:
        try:
            classes = element.get_attribute('class') or ''
            disabled = element.get_attribute('disabled')
            aria = element.get_attribute('aria-disabled')
            return 'is-disabled' in classes or bool(disabled) or aria == 'true'
        except Exception:
            return False

    def _current_exam_question_text(self) -> str:
        cards = self._visible_elements('div.el-card__body')
        if not cards:
            return ''
        return (cards[0].text or '').strip()

    def _goto_next_exam_question(self) -> bool:
        before = self._current_exam_question_text()
        nxt = self._find_clickable_by_text(('下一题',))
        if not nxt or self._is_disabled_element(nxt):
            return False
        self._click_element(nxt)
        if self._wait_exam_question_changed(before):
            return True
        current_no = self._exam_question_number(before)
        if current_no and self._click_exam_question_number(current_no + 1):
            if self._wait_exam_question_changed(before):
                return True
        self._log_warning('点击下一题后题目未切换 before=%s', before[:60])
        return False

    def _wait_exam_question_changed(self, before: str) -> bool:
        for _ in range(10):
            time.sleep(0.3)
            after = self._current_exam_question_text()
            if after and after != before:
                return True
        return False

    def _exam_question_number(self, text: str) -> int:
        match = re.search(r'第\s*(\d+)\s*题', text or '')
        return int(match.group(1)) if match else 0

    def _click_exam_question_number(self, number: int) -> bool:
        try:
            return bool(self.driver.execute_script(
                """
                const target = String(arguments[0]);
                const nodes = [...document.querySelectorAll('button, .el-button, a, span, li')];
                const hit = nodes.find(el => (el.innerText || '').trim() === target && (el.offsetParent || el.getClientRects().length));
                if (!hit) return false;
                hit.click();
                return true;
                """,
                number,
            ))
        except Exception:
            return False

    def _submit_exam(self):
        submit = self._find_clickable_by_text(('提交试卷', '交卷', '提交'))
        if not submit:
            raise RuntimeError('未找到交卷按钮')
        self._click_element(submit)
        time.sleep(1.2)
        dialog_info = {}
        try:
            dialog_info = self.driver.execute_script(
                """
                const box = document.querySelector('.el-message-box, .el-dialog, .el-overlay-dialog');
                const buttons = [...document.querySelectorAll('.el-message-box button, .el-dialog button, .el-overlay-dialog button')]
                  .map(el => (el.innerText || '').trim())
                  .filter(Boolean);
                return {
                  text: box ? (box.innerText || '').trim().slice(0, 200) : '',
                  buttons,
                  body: (document.body.innerText || '').replace(/\\s+/g, ' ').slice(0, 240)
                };
                """
            ) or {}
        except Exception:
            dialog_info = {}
        self._log_info('交卷点击后 dialog=%s', dialog_info)
        confirm = self._find_clickable_by_text(('确定提交', '确认提交', '确定', '确认'))
        if confirm:
            self._click_element(confirm)
            time.sleep(1.5)
        try:
            after = (self.driver.find_element('tag name', 'body').text or '').replace('\n', ' | ')[:240]
        except Exception:
            after = ''
        self._log_info('交卷确认后 url=%s body=%s', getattr(self.driver, 'current_url', ''), after)

    def _close_exam_window(self):
        current = None
        try:
            current = self.driver.current_window_handle
        except Exception:
            current = None
        try:
            if self.list_window and current and current != self.list_window:
                self.driver.close()
        except Exception:
            pass
        handles = list(self.driver.window_handles)
        if self.list_window and self.list_window in handles:
            self.driver.switch_to.window(self.list_window)
        elif handles:
            self.driver.switch_to.window(handles[0])
            self.list_window = handles[0]

    def _read_target_site_status(self, target: dict | None) -> tuple[str, str]:
        from selenium.webdriver.common.by import By

        self._open_our_course_page()
        table = self.driver.find_element(By.CLASS_NAME, 'el-table__body-wrapper')
        for tr in table.find_elements(By.TAG_NAME, 'tr'):
            row = self._read_course_row(tr)
            if not row:
                continue
            if self._row_matches_target(row['name'], target):
                return row['process'], row['status']
        return '', ''

    def _take_exam(self, link, course_name: str, target: dict | None):
        self._exam_in_progress = True
        exam_window_opened = False
        try:
            before = set(self.driver.window_handles)
            self._click_element(link)
            exam_window_opened = self._switch_to_new_window(before)
            if not exam_window_opened:
                self._log_info('点击考试后仍在当前页 url=%s', self.driver.current_url)
            else:
                self._log_info('已切换到考试页 url=%s title=%s', self.driver.current_url, self.driver.title)
            time.sleep(2)
            self._log_exam_page_snapshot('进入考试页后')

            answered = 0
            for index in range(1, EXAM_MAX_QUESTIONS + 1):
                question = self._extract_current_exam_question(index)
                self._log_info(
                    '考试作答 index=%s type=%s text=%s',
                    index, question['type'], (question.get('text') or '')[:80],
                )
                self._answer_current_exam_question(question, course_name)
                answered += 1
                if self._goto_next_exam_question():
                    continue
                self._submit_exam()
                break
            else:
                raise RuntimeError(f'考试题目超过上限 {EXAM_MAX_QUESTIONS}')

            self._log_info('考试已交卷 course=%s answered=%s', course_name, answered)
            self._close_exam_window()
            process = status = ''
            for _ in range(8):
                process, status = self._read_target_site_status(target)
                self._log_info(
                    '交卷后课表状态 course=%s process=%s status=%s',
                    course_name, process, status,
                )
                if decide_target_action(need_exam=True, process=process, status=status) == 'done':
                    break
                time.sleep(2)
            if decide_target_action(
                need_exam=True, process=process, status=status
            ) == 'done':
                self._mark_target_done(
                    (target or {}).get('targetId', ''),
                    (target or {}).get('name', '') or course_name,
                )
                self.current_target_id = ''
                self.current_target_name = ''
                self.current_need_exam = False
                if self._get_course_configs() and self._get_current_target() is None:
                    self._mark_course_complete()
                    return
                self._spawn_open_home()
                return
            self._record_exam_failure(target, f'交卷后仍为 {status or "未知状态"}')
        except Exception as exc:
            self._log_exception('考试流程失败 course=%s', course_name)
            try:
                self._close_exam_window()
            except Exception:
                pass
            if isinstance(exc, RuntimeError) and '失败次数过多' in str(exc):
                raise
            self._record_exam_failure(target, str(exc))
        finally:
            self._exam_in_progress = False
            self._last_list_refresh = time.time()
