"""
国家开放大学（GKXX）任务执行器

网站编码：GKXX
登录页：https://iam.pt.ouchn.cn/am/UI/Login
表单提交：https://iam.pt.ouchn.cn/am/oauth2/doLogin
课程页：https://lms.ouchn.cn/course/{courseId}/ng

极验无法自动识别。可见浏览器等待人工完成；无头模式直接失败。
只播放目录里未完成的 online_video，不拖进度，不调用活动完成接口。
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import unquote

from services.runners.selenium_runner import SeleniumTaskRunner
from services.task_runner import register_runner

LOGIN_URL = 'https://iam.pt.ouchn.cn/am/UI/Login'
PORTAL_URL = 'https://menhu.pt.ouchn.cn/site/ouchnPc/index'
COURSE_URL_TMPL = 'https://lms.ouchn.cn/course/{course_id}/ng#/'
ACTIVITY_URL_TMPL = (
    'https://lms.ouchn.cn/course/{course_id}/learning-activity/full-screen#/{activity_id}'
)
COURSE_ID_PATTERN = re.compile(r'/course/(\d+)')
MANUAL_CAPTCHA_SECONDS = 180
VIDEO_FAIL_LIMIT = 3
LOGIN_ERROR_MARKERS = (
    '密码错误',
    '用户名或密码',
    '账号或密码',
    '帐号或密码',
    '账号不存在',
    '帐号不存在',
    '已被锁定',
    '账号已锁定',
)
PROFILE_GATE_MARKERS = (
    '绑定手机',
    '请先绑定',
    '完善个人资料',
    '补充手机号',
    '补充手机',
)
RESUME_BUTTON_TEXTS = ('继续播放', '继续学习', '点击播放', '播放视频', '我知道了', '知道了')


def parse_course_id(raw) -> str:
    """从任务 class_id 解析 lms 课程 ID。"""
    text = unquote((raw or '').strip())
    if not text:
        raise RuntimeError('GKXX 任务缺少 class_id（课程 ID）')
    if text.isdigit():
        return text
    match = COURSE_ID_PATTERN.search(text)
    if match:
        return match.group(1)
    raise RuntimeError('GKXX class_id 须为课程 ID，或包含 /course/数字 的课程网址')


def geetest_banned(text: str) -> bool:
    """极验 60500：环境被拦截，不是验证码答错。"""
    body = text or ''
    return '极验封禁' in body or '60500' in body


def pending_videos(items: list[dict]) -> list[dict]:
    """保留未完成且带数字活动 ID 的视频。"""
    pending = []
    for item in items or []:
        if not isinstance(item, dict) or item.get('complete'):
            continue
        activity_id = str(item.get('id') or '').strip()
        if not activity_id.isdigit():
            continue
        pending.append({
            'id': activity_id,
            'title': (item.get('title') or activity_id).strip() or activity_id,
        })
    return pending


@register_runner('GKXX')
class GkxxTaskRunner(SeleniumTaskRunner):
    """国家开放大学：登录后播放指定课程中未完成的视频。"""

    def __init__(self, task, website):
        super().__init__(task, website)
        self.course_id = ''
        self.course_window = None
        self._login_ok = False
        self._captcha_notified = False
        self._geetest_ban_clicks = 0
        self._last_ban_click = 0.0
        self._failed_counts: dict[str, int] = {}
        self._played_ids: set[str] = set()

    def run_main(self):
        self._log_info(
            '开始任务 id=%s user=%s class_id=%s headless=%s',
            self.task.id, self.task.username, self.task.class_id, self.task.is_head,
        )
        try:
            self._prepare_config()
            self._init_browser(window_size=(1920, 1080))
            self._ensure_logged_in(max_rounds=5)
            self._open_course()
            self._play_course_loop()
            self._sync_task_status()
        except Exception:
            self._log_exception('任务 id=%s 执行失败', self.task.id)
            self._handle_run_exception()
            raise
        finally:
            self._finalize_run()

    def _prepare_config(self):
        self.course_id = parse_course_id(self.task.class_id)
        self._log_info('课程 courseId=%s', self.course_id)

    def _browser_user_data_dir(self) -> str:
        # 单独目录，避免沿用已被极验封禁的旧配置。
        return os.path.join(
            os.getcwd(), 'browser_data', self.log_tag, str(self.task.id),
            self.task.username, 'stealth',
        )

    def _init_browser(self, *, window_size: tuple[int, int] | None = None, extra_args: tuple[str, ...] = ()):
        """隐藏 webdriver 特征，否则极验会直接返回 60500 封禁。"""
        try:
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options
            from selenium.webdriver.chrome.service import Service
        except ImportError as exc:
            raise RuntimeError('请先安装 selenium: pip install selenium') from exc

        user_data_dir = self._browser_user_data_dir()
        os.makedirs(user_data_dir, exist_ok=True)

        options = Options()
        if self.task.is_head == '1':
            options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={user_data_dir}')
        options.add_argument('--disable-gpu')
        if window_size:
            options.add_argument(f'--window-size={window_size[0]},{window_size[1]}')
        options.add_argument('--start-maximized')
        options.add_argument('--lang=zh-CN')
        options.add_argument('--disable-blink-features=AutomationControlled')
        options.add_experimental_option('excludeSwitches', ['enable-automation'])
        options.add_experimental_option('useAutomationExtension', False)
        options.add_argument('--autoplay-policy=no-user-gesture-required')
        for arg in extra_args:
            options.add_argument(arg)

        from utils.chromedriver_manager import get_chromedriver_path

        chromedriver_path = get_chromedriver_path()
        service = Service(chromedriver_path)
        self._log_info('使用 chromedriver: %s', chromedriver_path)

        self.driver = webdriver.Chrome(service=service, options=options)
        self.driver.maximize_window()
        self.driver.implicitly_wait(10)
        try:
            self.driver.execute_cdp_cmd(
                'Page.addScriptToEvaluateOnNewDocument',
                {'source': """
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    window.chrome = window.chrome || { runtime: {} };
                    for (const key of Object.keys(window)) {
                        if (key.indexOf('cdc_') >= 0 || key.indexOf('$cdc_') >= 0) {
                            try { delete window[key]; } catch (e) {}
                        }
                    }
                """},
            )
        except Exception:
            self._log_warning('注入 anti-webdriver 脚本失败，继续尝试登录')
        self._log_info('浏览器已启动 headless=%s', self.task.is_head == '1')

    def _course_url(self) -> str:
        return COURSE_URL_TMPL.format(course_id=self.course_id)

    def _activity_url(self, activity_id: str) -> str:
        return ACTIVITY_URL_TMPL.format(course_id=self.course_id, activity_id=activity_id)

    # ------------------------------------------------------------------ login
    def _on_login_page(self, url: str | None = None) -> bool:
        current = url if url is not None else (self.driver.current_url or '')
        return 'iam.pt.ouchn.cn' in current and ('Login' in current or 'doLogin' in current)

    def _is_logged_in(self) -> bool:
        if not self.driver or not self._login_ok:
            return False
        if self._on_login_page():
            self._login_ok = False
            return False
        return True

    def _auto_login(self):
        self._driver_get(LOGIN_URL, label='登录页')
        self._fill_login_form()
        self._wait_login_result()
        self._login_ok = True
        self._log_info('登录页已通过 url=%s', self.driver.current_url)

    def _fill_login_form(self):
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        wait = WebDriverWait(self.driver, 20)
        name = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, 'input[name="name"]')))
        name.clear()
        name.send_keys(self.task.username or '')
        password = self.driver.find_element(By.CSS_SELECTOR, 'input[name="pwd"]')
        password.clear()
        password.send_keys(self.task.password or '')
        self.driver.execute_script(
            "var box=document.querySelector('#agreeCheckBox'); if(box){box.checked=true;}"
        )
        self.driver.find_element(By.CSS_SELECTOR, 'form button[type="submit"]').click()

    def _wait_login_result(self):
        """提交后若出现极验，可见浏览器等待人工，无头模式失败。"""
        saw_captcha = False
        deadline = time.time() + 20
        while time.time() < deadline:
            if self._stopped:
                raise RuntimeError('任务已停止')
            self._retry_geetest_ban()
            self._raise_if_login_error()
            if not self._on_login_page():
                return
            if self._geetest_visible():
                saw_captcha = True
                break
            time.sleep(1)
        if self._on_login_page():
            saw_captcha = saw_captcha or self._geetest_visible()
            self._wait_manual_captcha(saw_captcha)
        self._raise_if_login_error()
        if self._on_login_page():
            raise RuntimeError('登录失败，仍停留在统一身份认证页')

    def _wait_manual_captcha(self, saw_captcha: bool):
        if self.task.is_head == '1':
            raise RuntimeError('登录需要极验，请关闭无头模式后在浏览器中人工完成验证码')
        if not self._captcha_notified:
            self._captcha_notified = True
            self._log_info('请在浏览器中完成验证码，最多等待 %s 秒', MANUAL_CAPTCHA_SECONDS)
        deadline = time.time() + MANUAL_CAPTCHA_SECONDS
        while time.time() < deadline:
            if self._stopped:
                raise RuntimeError('任务已停止')
            self._retry_geetest_ban()
            self._raise_if_login_error()
            if not self._on_login_page():
                return
            time.sleep(2)
        if saw_captcha:
            raise RuntimeError('等待人工完成验证码超时')
        raise RuntimeError('登录失败，请检查账号密码或验证码')

    def _geetest_visible(self) -> bool:
        try:
            return bool(self.driver.execute_script(
                """
                const text = (document.body && document.body.innerText) || '';
                if (text.includes('Select in this order') || text.includes('请依次点击')
                    || text.includes('按顺序') || text.includes('极验封禁')) return true;
                return !!document.querySelector(
                    '.geetest_captcha, .geetest_box, .geetest_popup_ghost, iframe[src*="geetest"]'
                );
                """
            ))
        except Exception:
            return False

    def _page_text(self) -> str:
        try:
            return self.driver.execute_script(
                "return (document.body && document.body.innerText) || '';"
            ) or ''
        except Exception:
            return ''

    def _retry_geetest_ban(self):
        """封禁弹窗点「请点击重试」。连续失败则停止，避免反复触发风控。"""
        if not geetest_banned(self._page_text()):
            return
        now = time.time()
        if now - self._last_ban_click < 8:
            return
        self._last_ban_click = now
        self._geetest_ban_clicks += 1
        if self._geetest_ban_clicks > 2:
            raise RuntimeError(
                '极验封禁了当前浏览器（60500）。请关闭这个窗口，用任务重新打开的 Chrome 完成验证'
            )
        self._log_warning('极验封禁（60500），点击重试')
        try:
            self.driver.execute_script(
                """
                var nodes = document.querySelectorAll('button, div, span');
                for (var i = 0; i < nodes.length; i++) {
                    var text = (nodes[i].innerText || '').trim();
                    if (text === '请点击重试') {
                        nodes[i].click();
                        return;
                    }
                }
                """
            )
        except Exception:
            self._log_exception('点击极验重试失败')

    def _raise_if_login_error(self):
        text = self._page_text()
        for marker in LOGIN_ERROR_MARKERS:
            if marker in text:
                raise RuntimeError(f'登录失败：{marker}')

    def _raise_if_profile_gate(self):
        text = self._page_text()
        for marker in PROFILE_GATE_MARKERS:
            if marker in text:
                raise RuntimeError(f'登录后需要人工处理：{marker}')

    # ------------------------------------------------------------------ course
    def _open_course(self):
        entry = self._course_entry_href()
        self._driver_get(entry, label='课程页')
        time.sleep(2)
        if self._on_login_page():
            self._login_ok = False
            self._auto_login()
            entry = self._course_entry_href()
            self._driver_get(entry, label='课程页')
            time.sleep(2)
        if self.course_id not in (self.driver.current_url or ''):
            raise RuntimeError(f'课程页无法打开 courseId={self.course_id}')
        self._raise_if_profile_gate()
        self.course_window = self.driver.current_window_handle
        self._log_info('已打开课程页 url=%s', self.driver.current_url)

    def _course_entry_href(self) -> str:
        """门户「去学习」带 user_no、org_id，直接打开 /ng 时目录不会加载。"""
        self._driver_get(PORTAL_URL, label='课程门户')
        deadline = time.time() + 20
        while time.time() < deadline:
            if self._stopped:
                raise RuntimeError('任务已停止')
            href = self.driver.execute_script(
                """
                var id = arguments[0];
                var links = document.querySelectorAll('a[href*="/course/"]');
                for (var i = 0; i < links.length; i++) {
                    if (links[i].href.indexOf('/course/' + id + '/') >= 0) return links[i].href;
                }
                return '';
                """,
                self.course_id,
            )
            if href:
                self._log_info('课程入口 %s', href)
                return href
            time.sleep(1)
        raise RuntimeError(f'门户「我的课程」里没有 courseId={self.course_id} 的去学习链接')

    def _scan_videos(self) -> list[dict]:
        deadline = time.time() + 40
        last = []
        while time.time() < deadline:
            if self._stopped:
                return []
            self._expand_modules()
            last = self._scan_videos_once()
            if last and self._all_modules_expanded():
                return last
            time.sleep(1)
        return last

    def _expand_modules(self) -> None:
        try:
            clicked = self.driver.execute_script(
                """
                var clicked = 0;
                document.querySelectorAll('.module').forEach(function (mod) {
                    if (mod.classList.contains('expanded')) return;
                    var btn = mod.querySelector('a.expand-collapse-button');
                    if (!btn) return;
                    btn.click();
                    clicked += 1;
                });
                return clicked;
                """
            )
            if clicked:
                self._log_info('展开课程目录 %s 个专题', clicked)
        except Exception:
            self._log_exception('展开课程目录失败')

    def _all_modules_expanded(self) -> bool:
        try:
            return bool(self.driver.execute_script(
                """
                var mods = document.querySelectorAll('.module');
                if (!mods.length) return false;
                for (var i = 0; i < mods.length; i++) {
                    if (!mods[i].querySelector('a.expand-collapse-button')) continue;
                    if (!mods[i].classList.contains('expanded')) return false;
                }
                return true;
                """
            ))
        except Exception:
            return False

    def _scan_videos_once(self) -> list[dict]:
        try:
            items = self.driver.execute_script(
                """
                var items = [];
                document.querySelectorAll('.learning-activity').forEach(function (el) {
                    var summary = el.querySelector('.activity-summary[ng-switch-when="online_video"]');
                    if (!summary) return;
                    var id = (el.id || '').replace(/\\D/g, '');
                    if (!id) return;
                    var titleNode = summary.querySelector('.activity-title .title');
                    items.push({
                        id: id,
                        title: titleNode ? (titleNode.textContent || '').trim() : id,
                        complete: !!el.querySelector('.completeness.full')
                    });
                });
                return items;
                """
            )
        except Exception:
            self._log_exception('扫描课程目录失败')
            return []
        return items or []

    def _play_course_loop(self):
        while not self._stopped:
            videos = self._scan_videos()
            if not videos:
                raise RuntimeError('这门课没有可播放的视频，或课程目录未加载')
            pending = [
                item for item in pending_videos(videos)
                if item['id'] not in self._played_ids
            ]
            done = len(videos) - len(pending_videos(videos))
            self._log_info('课程视频 %s 个，未完成 %s 个', len(videos), len(pending))
            if not pending:
                self.is_complete = True
                self._update_task_progress(f'{len(videos)}/{len(videos)} 视频已完成')
                return
            current = pending[0]
            activity_id = current['id']
            if self._failed_counts.get(activity_id, 0) >= VIDEO_FAIL_LIMIT:
                raise RuntimeError(f'视频播放失败：{current["title"]}')
            self._update_task_progress(f'{done + 1}/{len(videos)} {current["title"]}')
            if self._play_one(current):
                self._played_ids.add(activity_id)
                continue
            self._failed_counts[activity_id] = self._failed_counts.get(activity_id, 0) + 1
            self._log_warning(
                '视频未播完 title=%s 失败次数=%s',
                current['title'], self._failed_counts[activity_id],
            )

    def _play_one(self, item: dict) -> bool:
        activity_id = item['id']
        self._log_info('开始播放 activity=%s title=%s', activity_id, item['title'])
        before = set(self.driver.window_handles)
        self._click_activity(activity_id)
        play_window = self._switch_new_window(before)
        if not self._wait_video(15):
            self._driver_get(self._activity_url(activity_id), label='播放页')
            if not self._wait_video(20):
                self._return_to_course(play_window)
                return False
        ended = self._watch_until_end()
        self._return_to_course(play_window)
        return ended

    def _click_activity(self, activity_id: str):
        clicked = self.driver.execute_script(
            """
            var id = arguments[0];
            var el = document.getElementById('learning-activity-' + id)
                || document.querySelector('.learning-activity[id$="' + id + '"]');
            if (!el) return false;
            var area = el.querySelector('.clickable-area') || el;
            area.click();
            return true;
            """,
            activity_id,
        )
        if not clicked:
            self._log_warning('目录中未点到活动，改为打开播放地址 activity=%s', activity_id)
            self._driver_get(self._activity_url(activity_id), label='播放页')

    def _switch_new_window(self, before: set[str]) -> str | None:
        deadline = time.time() + 8
        while time.time() < deadline:
            opened = set(self.driver.window_handles) - before
            if opened:
                handle = opened.pop()
                self.driver.switch_to.window(handle)
                self._log_info('切换到播放窗口')
                return handle
            time.sleep(0.5)
        return None

    def _return_to_course(self, play_window: str | None):
        try:
            if play_window and play_window in self.driver.window_handles:
                self.driver.switch_to.window(play_window)
                self.driver.close()
            if self.course_window and self.course_window in self.driver.window_handles:
                self.driver.switch_to.window(self.course_window)
            self._driver_get(self._course_url(), label='课程页')
            time.sleep(2)
        except Exception:
            self._log_exception('返回课程页失败')

    def _wait_video(self, timeout: int) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._stopped:
                return False
            state = self._video_state(play=False)
            if state and state.get('found'):
                return True
            time.sleep(1)
        return False

    def _watch_until_end(self) -> bool:
        stall = 0
        last_time = -1.0
        missing = 0
        deadline = time.time() + 3 * 60 * 60
        while time.time() < deadline:
            if self._stopped:
                return False
            state = self._video_state(play=True)
            self._click_resume()
            if not state or not state.get('found'):
                missing += 1
                if missing >= 20:
                    return False
                time.sleep(2)
                continue
            missing = 0
            current = float(state.get('current') or 0)
            duration = float(state.get('duration') or 0)
            if state.get('ended') or (duration > 1 and current >= duration - 1):
                time.sleep(3)
                self._log_info('视频已播完 current=%s duration=%s', current, duration)
                return True
            if current <= last_time + 0.4:
                stall += 1
            else:
                stall = 0
            last_time = current
            if stall >= 45:
                self._log_warning('视频进度停滞 current=%s', current)
                return False
            time.sleep(2)
        return False

    def _video_state(self, play: bool) -> dict | None:
        try:
            return self.driver.execute_script(
                """
                function visit(doc, shouldPlay) {
                    if (!doc) return null;
                    var video = doc.querySelector('video');
                    if (video) {
                        if (shouldPlay && video.paused && !video.ended) {
                            try { video.muted = true; } catch (e) {}
                            var pending = video.play();
                            if (pending && pending.catch) pending.catch(function () {});
                        }
                        return {
                            found: true,
                            ended: !!video.ended,
                            paused: !!video.paused,
                            current: video.currentTime || 0,
                            duration: isFinite(video.duration) ? video.duration : 0
                        };
                    }
                    var frames = doc.querySelectorAll('iframe');
                    for (var i = 0; i < frames.length; i++) {
                        try {
                            var inner = visit(frames[i].contentDocument, shouldPlay);
                            if (inner) return inner;
                        } catch (e) {}
                    }
                    return null;
                }
                return visit(document, arguments[0]);
                """,
                play,
            )
        except Exception:
            return None

    def _click_resume(self):
        try:
            self.driver.execute_script(
                """
                var labels = arguments[0];
                var nodes = document.querySelectorAll('button, a, .vjs-big-play-button');
                for (var i = 0; i < nodes.length; i++) {
                    var text = (nodes[i].innerText || nodes[i].textContent || '').trim();
                    if (!text) continue;
                    if (text.indexOf('提交') >= 0 || text.indexOf('交卷') >= 0) continue;
                    for (var j = 0; j < labels.length; j++) {
                        if (text === labels[j] || text.indexOf(labels[j]) >= 0) {
                            nodes[i].click();
                            return;
                        }
                    }
                }
                """,
                list(RESUME_BUTTON_TEXTS),
            )
        except Exception:
            return
