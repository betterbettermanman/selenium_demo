"""
广元专技培训（GYJS）任务执行器

网站编码：GYJS
站点：https://www.gysjxjy.com/
这是广元开放大学老站（专技人员培训入口），与端口 90 的广元公需课（GYGX）不是同一套系统。

登录：首页「专技人员培训入口」身份证号 + 密码，提交 login1.asp，无图形验证码。
学习：studentmanage/mytraining.asp 按 PlanID 进入培训班，再打开 play.asp 播放未完成课件。
课件在 iframe 内，离开页面会暂停计时；约每 15 分钟弹出防挂机提示，需点确定后继续。
进度达到 90% 时站点按完成计。不做考试、不改播放倍速、不伪造学习时长。

任务 class_id 填培训计划 PlanID，或带 PlanID 的详情地址。
"""
from __future__ import annotations

import re
import threading
import time
from urllib.parse import unquote

from services.runners.selenium_runner import SeleniumTaskRunner
from services.task_runner import register_runner

GYJS_HOME_URL = 'https://www.gysjxjy.com/'
GYJS_TRAINING_URL = 'https://www.gysjxjy.com/studentmanage/mytraining.asp'
PLAN_ID_PATTERN = re.compile(r'[?&]PlanID=([^&#\s]+)', re.I)
PERCENT_PATTERN = re.compile(r'(\d+(?:\.\d+)?)\s*%')
DONE_MARKERS = ('已完成', '已学完', '完成学习')
# 站点说明：学习进度 >=90% 按 100% 记完成
DONE_PERCENT = 90.0


def parse_plan_id(raw: str) -> str:
    """从任务 class_id 取出培训计划 PlanID。纯 ID 原样返回，网址取 PlanID 参数。"""
    text = (raw or '').strip()
    if not text:
        raise RuntimeError('GYJS 任务缺少 class_id（培训计划 PlanID）')
    match = PLAN_ID_PATTERN.search(text)
    if match:
        return unquote(match.group(1)).strip()
    if text.lower().startswith('http'):
        raise RuntimeError('GYJS class_id 网址里没有 PlanID')
    return text


def extract_progress_percent(text: str):
    matches = PERCENT_PATTERN.findall(text or '')
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def row_is_done(text: str) -> bool:
    """课表行已完成：文案含完成标记，或进度达到站点完成线。"""
    body = text or ''
    if any(marker in body for marker in DONE_MARKERS):
        return True
    percent = extract_progress_percent(body)
    return percent is not None and percent >= DONE_PERCENT


def summarize_lesson_rows(row_texts: list[str]) -> tuple[int, int]:
    total = 0
    done = 0
    for text in row_texts:
        if not (text or '').strip():
            continue
        total += 1
        if row_is_done(text):
            done += 1
    return done, total


@register_runner('GYJS')
class GyjsTaskRunner(SeleniumTaskRunner):
    """广元专技培训（www.gysjxjy.com）执行器。"""

    def __init__(self, task, website):
        super().__init__(task, website)
        self.plan_id = ''
        self.list_url = ''
        self.list_window = None
        self.play_window = None
        self._play_done_event = threading.Event()
        self._lesson_attempts: dict[str, int] = {}

    def run_main(self):
        self._log_info(
            '开始任务 id=%s user=%s class_id=%s headless=%s',
            self.task.id, self.task.username, self.task.class_id, self.task.is_head,
        )
        try:
            self.plan_id = parse_plan_id(self.task.class_id)
            self._log_info('培训计划 PlanID=%s', self.plan_id)
            self._init_browser(
                window_size=(1920, 1080),
                extra_args=(
                    '--autoplay-policy=no-user-gesture-required',
                    '--disable-background-timer-throttling',
                    '--disable-backgrounding-occluded-windows',
                    '--disable-renderer-backgrounding',
                ),
            )
            self.driver.implicitly_wait(2)
            self._enable_page_focus()
            self._ensure_logged_in(max_rounds=3)
            self._open_plan()
            self._play_course_loop()
            self._sync_task_status()
        except Exception:
            self._log_exception('任务 id=%s 执行失败', self.task.id)
            self._handle_run_exception()
            raise
        finally:
            self._finalize_run()

    # ------------------------------------------------------------------ login
    def _is_logged_in(self) -> bool:
        self._open(GYJS_TRAINING_URL, '我的培训班')
        return self._training_page_ready()

    def _auto_login(self):
        self._open(GYJS_HOME_URL, '首页')
        submitted = self.driver.execute_script(
            """
            const form = document.querySelector('#login1 form');
            if (!form) return false;
            const account = form.querySelector('[name="User_Account"]');
            const password = form.querySelector('[name="User_Pwd"]');
            if (!account || !password) return false;
            account.value = arguments[0];
            password.value = arguments[1];
            form.submit();
            return true;
            """,
            self.task.username,
            self.task.password,
        )
        if not submitted:
            raise RuntimeError('未找到专技人员登录表单')
        time.sleep(2)
        alert_text = self._accept_alert()
        if alert_text and ('失败' in alert_text or '错误' in alert_text or '不存在' in alert_text):
            self._log_warning('登录未成功: %s', alert_text[:80])
        else:
            self._log_info('已提交专技人员登录')

    def _training_page_ready(self) -> bool:
        alert_text = self._accept_alert()
        if alert_text and ('没有登录' in alert_text or '登录失败' in alert_text or '超时' in alert_text):
            return False
        try:
            source = self.driver.page_source or ''
        except Exception:
            self._accept_alert()
            return False
        if '没有登录' in source or '登录失败' in source:
            return False
        url = (self.driver.current_url or '').lower()
        return 'studentmanage' in url

    # ------------------------------------------------------------------- plan
    def _open_plan(self):
        self._open(GYJS_TRAINING_URL, '我的培训班')
        if not self._training_page_ready():
            raise RuntimeError('打开我的培训班时未登录')
        if not self._click_plan_entry():
            raise RuntimeError(f'我的培训班中未找到计划 {self.plan_id}')
        if not self._wait_lesson_page(timeout=20):
            raise RuntimeError(f'未进入计划课件列表 PlanID={self.plan_id}')
        end = time.time() + 15
        while time.time() < end and not self._lesson_links():
            time.sleep(0.5)
        self.list_window = self.driver.current_window_handle
        self.list_url = self.driver.current_url
        self._sync_lesson_progress()
        self._log_info('课件列表已打开 url=%s', self.list_url)

    def _click_plan_entry(self) -> bool:
        from selenium.webdriver.common.by import By

        anchors = self.driver.find_elements(By.CSS_SELECTOR, 'a')
        matched = []
        for anchor in anchors:
            href = anchor.get_attribute('href') or ''
            text = (anchor.text or '').strip()
            blob = f'{href} {text}'
            if self.plan_id.lower() not in blob.lower():
                continue
            matched.append(anchor)

        chosen = None
        for anchor in matched:
            href = (anchor.get_attribute('href') or '').lower()
            text = (anchor.text or '').strip()
            if 'mytrainingdetail' in href or '进入学习' in text:
                chosen = anchor
                break
        if chosen is None and matched:
            chosen = matched[0]
        if chosen is None:
            self._log_warning('培训班列表没有匹配 PlanID=%s 的链接', self.plan_id)
            return False

        href = chosen.get_attribute('href') or ''
        self._log_info('进入培训计划 href=%s text=%s', href[:180], (chosen.text or '').strip()[:40])
        try:
            chosen.click()
        except Exception:
            self.driver.execute_script('arguments[0].click();', chosen)
        time.sleep(2)
        self._accept_alert()
        return True

    def _wait_lesson_page(self, timeout=20) -> bool:
        end = time.time() + timeout
        while time.time() < end and self.is_running:
            self._accept_alert()
            url = (self.driver.current_url or '').lower()
            if 'mytrainingdetail' in url or 'play.asp' in url:
                return True
            if self._lesson_links():
                return True
            time.sleep(0.5)
        return False

    # --------------------------------------------------------------- play loop
    def _play_course_loop(self):
        while self.is_running and not self.is_complete and not self._stopped:
            self._ensure_on_list_window()
            target = self._find_first_unfinished()
            if target is None:
                if not self._lesson_links():
                    raise RuntimeError('课件列表为空，没有可播放的进入学习链接')
                self._log_info('本计划课件均已完成')
                self._mark_course_complete()
                return

            title, href, link = target
            attempts = self._lesson_attempts.get(href, 0) + 1
            self._lesson_attempts[href] = attempts
            if attempts > 2:
                raise RuntimeError(f'课件无法继续播放: {title}')
            self._log_info('准备播放: %s attempt=%s', title, attempts)

            before_handles = set(self.driver.window_handles)
            try:
                link.click()
            except Exception:
                self.driver.execute_script('arguments[0].click();', link)

            play_handle = self._wait_new_window(before_handles, timeout=8)
            same_window = play_handle is None
            if play_handle:
                self.play_window = play_handle
                self.driver.switch_to.window(play_handle)
            else:
                self._accept_alert()
                if 'play.asp' not in (self.driver.current_url or '').lower():
                    self._log_warning('点击后未打开播放页，刷新列表后重试')
                    self._refresh_lesson_list()
                    continue
                self.play_window = self.driver.current_window_handle

            self._log_info('已进入播放页 url=%s', self.driver.current_url)
            self._enable_page_focus()
            time.sleep(2)
            self._accept_alert()
            self._start_courseware()

            self._play_done_event.clear()
            self._start_monitor_thread(self._monitor_play_progress, suffix='play')
            self._play_done_event.wait()

            self._leave_play_page(same_window)
            self._refresh_lesson_list()
            time.sleep(1)

        if self.is_running and not self._stopped and not self.is_complete:
            self._log_warning('播放循环结束但未标记完成')

    def _ensure_on_list_window(self):
        if self.list_window and self.list_window in self.driver.window_handles:
            self.driver.switch_to.window(self.list_window)
        url = (self.driver.current_url or '').lower()
        if self.list_url and 'mytrainingdetail' not in url:
            self._open(self.list_url, '课件列表')

    def _lesson_links(self):
        from selenium.webdriver.common.by import By

        found = []
        seen = set()
        try:
            anchors = self.driver.find_elements(By.CSS_SELECTOR, 'a')
        except Exception:
            self._accept_alert()
            return found
        for anchor in anchors:
            href = anchor.get_attribute('href') or ''
            key = href.lower()
            if 'play.asp' not in key and 'courseware_csid' not in key:
                continue
            if key in seen:
                continue
            seen.add(key)
            found.append(anchor)
        return found

    def _find_first_unfinished(self):
        links = self._lesson_links()
        row_texts = []
        unfinished = None
        for link in links:
            href = link.get_attribute('href') or ''
            row_text = self._row_text(link)
            row_texts.append(row_text)
            if unfinished is None and not row_is_done(row_text):
                title = ''
                for line in row_text.splitlines():
                    line = line.strip()
                    if line and line not in ('进入学习', '开始学习', '继续学习'):
                        title = line
                        break
                unfinished = (title or '未命名课件', href, link)
        if row_texts:
            done, total = summarize_lesson_rows(row_texts)
            self._update_task_progress(f'{done}/{total}')
            self._log_info('课表进度 已完成=%s/%s', done, total)
        return unfinished

    def _row_text(self, link) -> str:
        from selenium.webdriver.common.by import By

        try:
            row = link.find_element(By.XPATH, './ancestor::tr[1]')
            text = (row.text or '').strip()
            if text:
                return text
        except Exception:
            pass
        try:
            parent = link.find_element(By.XPATH, './parent::*')
            return (parent.text or link.text or '').strip()
        except Exception:
            return (link.text or '').strip()

    def _sync_lesson_progress(self):
        self._find_first_unfinished()

    def _wait_new_window(self, before_handles: set, timeout=8):
        end = time.time() + timeout
        while time.time() < end and self.is_running:
            self._accept_alert()
            new_ones = set(self.driver.window_handles) - before_handles
            if new_ones:
                return next(iter(new_ones))
            time.sleep(0.4)
        return None

    def _leave_play_page(self, same_window: bool):
        if same_window:
            if self.list_url:
                self._open(self.list_url, '课件列表')
            return
        try:
            if self.play_window and self.play_window in self.driver.window_handles:
                self.driver.switch_to.window(self.play_window)
                self.driver.close()
                self._log_info('已关闭播放页')
        except Exception:
            self._log_exception('关闭播放页失败')
        finally:
            self.play_window = None
        self._ensure_on_list_window()

    def _refresh_lesson_list(self):
        self._ensure_on_list_window()
        try:
            self.driver.refresh()
            time.sleep(1)
            self._accept_alert()
        except Exception:
            if self.list_url:
                self._open(self.list_url, '课件列表')
        self._sync_lesson_progress()

    # ------------------------------------------------------------ courseware
    def _start_courseware(self):
        self._visit_frames(self._click_start_and_resume)
        self.driver.switch_to.default_content()

    def _monitor_play_progress(self):
        self._log_info('开始监控播放进度')
        last_pos = -1.0
        stuck_rounds = 0
        started = time.time()
        try:
            while self.is_running and not self._stopped:
                if self.play_window and self.play_window not in self.driver.window_handles:
                    self._log_warning('播放窗口已关闭')
                    break
                try:
                    if self.play_window:
                        self.driver.switch_to.window(self.play_window)
                except Exception:
                    break

                self._accept_alert()
                self._enable_page_focus()
                snapshot = self._visit_frames(self._read_and_resume_player)
                self.driver.switch_to.default_content()

                if snapshot and snapshot.get('done'):
                    self._log_info('当前课件播放完成')
                    break

                pos = None if not snapshot else snapshot.get('pos')
                percent = None if not snapshot else snapshot.get('percent')
                if percent is not None:
                    self._log_info('播放进度: %.1f%%', percent)
                if pos is None:
                    stuck_rounds += 1
                elif abs(pos - last_pos) < 0.5:
                    stuck_rounds += 1
                else:
                    stuck_rounds = 0
                    last_pos = pos

                if stuck_rounds >= 40:
                    self._log_warning('播放进度长时间没有前进，返回课表核对')
                    break
                if time.time() - started > 4 * 60 * 60:
                    self._log_warning('单节播放超过 4 小时，返回课表核对')
                    break
                time.sleep(3)
        finally:
            try:
                self.driver.switch_to.default_content()
            except Exception:
                pass
            self._play_done_event.set()

    def _visit_frames(self, callback, depth=0):
        """在当前文档和子 iframe 中执行 callback，返回第一个非空结果。"""
        from selenium.webdriver.common.by import By

        try:
            found = callback()
            if found:
                return found
        except Exception:
            self._accept_alert()

        if depth >= 4:
            return None
        try:
            frames = self.driver.find_elements(By.CSS_SELECTOR, 'iframe, frame')
        except Exception:
            self._accept_alert()
            return None
        for frame in frames:
            try:
                self.driver.switch_to.frame(frame)
            except Exception:
                continue
            found = self._visit_frames(callback, depth + 1)
            try:
                self.driver.switch_to.parent_frame()
            except Exception:
                self.driver.switch_to.default_content()
            if found:
                return found
        return None

    def _click_start_and_resume(self):
        clicked = self.driver.execute_script(
            """
            const visible = (el) => {
              if (!el) return false;
              const style = getComputedStyle(el);
              return style.display !== 'none' && style.visibility !== 'hidden' && el.offsetWidth > 0;
            };
            const init = document.getElementById('initPanel');
            if (visible(init)) {
              const cont = document.getElementById('continueStudyButton');
              const begin = document.getElementById('beginStudyButton');
              if (visible(cont)) { cont.click(); return 'continue'; }
              if (begin) { begin.click(); return 'begin'; }
            }
            if (window.videoPause && typeof setVideoPlay === 'function') {
              setVideoPlay();
              return 'resume';
            }
            const video = document.querySelector('video');
            if (video && video.paused) {
              video.play().catch(() => {});
              return 'video';
            }
            return '';
            """
        )
        if clicked:
            self._log_info('课件操作: %s', clicked)
            return clicked
        return None

    def _read_and_resume_player(self):
        data = self.driver.execute_script(
            """
            if (window.videoPlayEnd === true || window.playstate === 'completed') {
              return {done: true, percent: 100, pos: 0};
            }
            if (window.videoPause && typeof setVideoPlay === 'function') {
              setVideoPlay();
            }
            const video = document.querySelector('video');
            if (video && video.paused && video.currentTime < (video.duration || 1) - 1) {
              video.play().catch(() => {});
            }
            if (typeof jwplayer === 'function') {
              for (const id of ['media1', 'media2', 'media3']) {
                try {
                  const player = jwplayer(id);
                  const dur = player.getDuration ? player.getDuration() : 0;
                  const pos = player.getPosition ? player.getPosition() : 0;
                  if (dur && dur > 1) {
                    return {done: pos >= dur - 1.5, percent: (pos / dur) * 100, pos: pos};
                  }
                } catch (e) {}
              }
            }
            if (video && video.duration && video.duration > 1) {
              return {
                done: !!video.ended,
                percent: (video.currentTime / video.duration) * 100,
                pos: video.currentTime
              };
            }
            return null;
            """
        )
        if not data:
            return None
        return data

    # ------------------------------------------------------------------ utils
    def _open(self, url: str, label: str):
        from selenium.common.exceptions import UnexpectedAlertPresentException

        try:
            self._driver_get(url, label=label)
        except UnexpectedAlertPresentException:
            self._accept_alert()
            self._driver_get(url, label=label)
        self._accept_alert()

    def _accept_alert(self) -> str:
        try:
            alert = self.driver.switch_to.alert
            text = alert.text or ''
            alert.accept()
            if text:
                self._log_info('已确认提示: %s', text.replace('\n', ' ')[:80])
            return text
        except Exception:
            return ''

    def _enable_page_focus(self):
        """让课件脚本认为页面处于前台，否则离开窗口会停止计时。"""
        try:
            self.driver.execute_cdp_cmd('Emulation.setFocusEmulationEnabled', {'enabled': True})
        except Exception:
            self._log_warning('无法保持页面焦点，请把浏览器窗口留在前台')
