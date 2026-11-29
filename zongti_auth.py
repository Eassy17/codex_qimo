"""综合体育馆预约：登录并获取网站 token。"""

import json
import os
import sys
import time
from pathlib import Path

VERSION_PACKAGES = Path(__file__).with_name(
    f".zongti_packages_py{sys.version_info.major}{sys.version_info.minor}"
)
LEGACY_PACKAGES = Path(__file__).with_name(".zongti_packages")
if VERSION_PACKAGES.exists():
    sys.path.insert(0, str(VERSION_PACKAGES))
elif sys.version_info[:2] == (3, 12) and LEGACY_PACKAGES.exists():
    sys.path.insert(0, str(LEGACY_PACKAGES))

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait


HOME_URL = "https://www.sports.tsinghua.edu.cn/venue/index.html#/home"
USERNAME = os.getenv("QIMO_USERNAME", "")
PASSWORD = os.getenv("QIMO_PASSWORD", "")


def _decode_headers(raw_value):
    value = raw_value
    for _ in range(2):
        if isinstance(value, str):
            value = json.loads(value)
    return value if isinstance(value, dict) else {}


def _find_visible_enabled(driver, selectors):
    """从多个定位方式中返回第一个真正可见、可操作的元素。"""
    for by, value in selectors:
        try:
            elements = driver.find_elements(by, value)
        except Exception:
            continue
        for element in elements:
            try:
                if element.is_displayed() and element.is_enabled():
                    return element
            except Exception:
                # 页面切换时元素可能瞬间失效，交给等待器继续寻找。
                continue
    return False


def get_login_token(timeout_seconds=120):
    """持续尝试登录直到成功；Ctrl+C 可停止，不打印账号、密码或 token。"""
    if not USERNAME or not PASSWORD:
        raise RuntimeError("请先设置 QIMO_USERNAME 和 QIMO_PASSWORD 环境变量")

    driver_path = Path(__file__).with_name("chromedriver.exe")
    if not driver_path.exists():
        raise FileNotFoundError(f"未找到浏览器驱动：{driver_path}")

    attempt = 0
    while True:
        attempt += 1
        print(f"开始第 {attempt} 次登录尝试……")
        try:
            return _login_once(timeout_seconds, driver_path)
        except Exception as exc:
            detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            print(f"打开网站或登录失败：{detail}")
            print("5 秒后重新尝试登录；按 Ctrl+C 可停止。")
            time.sleep(5)


def _login_once(timeout_seconds, driver_path):
    """执行一轮登录，失败或结束时清理本轮浏览器。"""
    driver = None
    stage = "启动浏览器"
    try:
        options = webdriver.ChromeOptions()
        driver = webdriver.Chrome(service=Service(str(driver_path)), options=options)
        driver.implicitly_wait(1)
        driver.set_page_load_timeout(30)
        stage = "打开体育场馆网站"
        driver.get(HOME_URL)

        user_selectors = ((By.ID, "i_user"),)
        entry_selectors = (
            (By.XPATH, "//*[self::button or self::a][contains(., '统一身份认证登录')]"),
            (By.CSS_SELECTOR, "button.el-button.el-button--primary"),
            (By.CSS_SELECTOR, "a.el-button.el-button--primary"),
        )
        stage = "等待登录入口"

        def login_entry_ready(current_driver):
            if _find_visible_enabled(current_driver, user_selectors):
                return ("form", None)
            button = _find_visible_enabled(current_driver, entry_selectors)
            return ("button", button) if button else False

        entry_kind, entry_button = WebDriverWait(driver, 30).until(
            login_entry_ready
        )
        if entry_kind == "button":
            stage = "点击统一身份认证入口"
            driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", entry_button
            )
            entry_button.click()

        stage = "等待可见的账号输入框"
        username_field = WebDriverWait(driver, 30).until(
            lambda d: _find_visible_enabled(d, user_selectors)
        )
        stage = "等待可见的密码输入框"
        password_field = WebDriverWait(driver, 30).until(
            lambda d: _find_visible_enabled(d, ((By.ID, "i_pass"),))
        )
        stage = "填写账号和密码"
        username_field.clear()
        username_field.send_keys(USERNAME)
        password_field.clear()
        password_field.send_keys(PASSWORD)

        stage = "等待可点击的认证登录按钮"
        submit_button = WebDriverWait(driver, 30).until(
            lambda d: _find_visible_enabled(
                d,
                (
                    (By.CSS_SELECTOR, ".btn.btn-lg.btn-primary.btn-block"),
                    (By.XPATH, "//*[self::button or self::a][contains(., '登录')]"),
                ),
            )
        )
        stage = "点击认证登录按钮"
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});", submit_button
        )
        submit_button.click()

        print("请在打开的浏览器中完成可能出现的验证码或二次验证。")

        def read_token(current_driver):
            raw_headers = current_driver.execute_script(
                "return window.localStorage.getItem('headers');"
            )
            if not raw_headers:
                return False
            try:
                return _decode_headers(raw_headers).get("token") or False
            except (TypeError, json.JSONDecodeError):
                return False

        stage = "等待登录令牌"
        token = WebDriverWait(driver, timeout_seconds).until(read_token)
        print("登录成功，已取得预约令牌。")
        return token
    except Exception as exc:
        detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        raise RuntimeError(f"{stage}失败：{detail}") from exc
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                # 清理失败不能掩盖登录结果，也不能阻止下一轮重试。
                pass
