"""定时抢预约清华大学气膜馆羽毛球场地。

运行本文件即可。程序会在登录前输入场地、时段和开抢时间，
到点后持续查询并提交，直到预约成功或用户按 Ctrl+C 停止。
"""

import os
import re
import threading
import time
from datetime import datetime, timedelta

import zongti_booking as booking_core
from qimo_auth import get_login_token
from zongti_api import SIGN_KEY


VENUE_NAME = "气膜馆羽毛球"

# 来自原气膜馆脚本中实际使用过的场景标识；场地和场次仍动态查询。
SCENE_UUID = "de6ee04a27c940029d13b7d5f1ef8ce4"
COURT_NUMBERS = tuple(range(1, 13))


_original_load_scene_context = booking_core.load_scene_context


def load_qimo_scene_context(token, interactive=False):
    booking_core.SCENE_UUID = SCENE_UUID
    try:
        return _original_load_scene_context(token, interactive=interactive)
    except RuntimeError as exc:
        message = str(exc).replace("综体羽毛球", VENUE_NAME)
        raise RuntimeError(message) from exc


def choose_requested_site_names():
    print("\n气膜馆羽毛球场地：羽1 至 羽12")
    raw = input(
        "请输入场地编号，多个用英文逗号分隔（例如 12 或 10,11,12）："
    ).strip()
    selected = []
    try:
        for value in raw.split(","):
            court_number = int(value.strip())
            if court_number not in COURT_NUMBERS:
                raise ValueError
            site_name = f"羽{court_number}"
            if site_name not in selected:
                selected.append(site_name)
    except ValueError as exc:
        raise ValueError(f"场地编号无效：{raw}；气膜馆只能选择 1 至 12") from exc
    if not selected:
        raise ValueError("至少选择一个场地")
    return selected


def _site_matches_requested_number(site, requested_numbers):
    site_name = site.get("siteName") or site.get("name") or ""
    numbers = re.findall(r"\d+", site_name)
    if not numbers:
        return False
    # 兼容网站使用“羽12”“羽毛球12号场”等命名方式。
    return int(numbers[0]) in requested_numbers


def wait_for_target_candidates(
    token,
    context,
    reserve_date,
    requested_site_names,
    selected_times,
    deadline,
):
    """在本轮预约的截止时间内查询目标场地。"""
    requested_numbers = {
        int(value)
        for name in requested_site_names
        for value in re.findall(r"\d+", name)
    }
    last_message_time = 0.0
    interval = booking_core.AVAILABILITY_QUERY_INTERVAL
    delay = interval

    while time.monotonic() < deadline:
        try:
            sites = booking_core.load_available_sites(
                token, context, reserve_date
            )
            target_sites = [
                site
                for site in sites
                if _site_matches_requested_number(site, requested_numbers)
            ]
            candidates = booking_core.build_candidates(
                target_sites, selected_times, reserve_date
            )
            if candidates:
                return candidates
            last_error = None
            delay = interval
        except Exception as exc:
            last_error = exc
            delay = max(interval, min(delay * 2, 15))

        now = time.monotonic()
        if now - last_message_time >= 10:
            if last_error:
                print(f"查询暂时失败，正在继续重试：{last_error}")
            else:
                print("目标场次尚未出现，正在继续查询……")
            last_message_time = now
        time.sleep(max(0, min(delay, deadline - now)))
    return []


def configure_core():
    """把通用定时抢场流程切换为气膜馆配置。"""
    booking_core.SCENE_UUID = SCENE_UUID
    booking_core.get_login_token = get_login_token
    booking_core.load_scene_context = load_qimo_scene_context
    booking_core.choose_requested_site_names = choose_requested_site_names
    booking_core.wait_for_target_candidates = wait_for_target_candidates
    booking_core.MEMBER_UUID = os.getenv("QIMO_MEMBER_UUID", "").strip()
    booking_core.TIME_OPTIONS = booking_core.QIMO_TIME_OPTIONS
    booking_core.DAYS_AHEAD = int(os.getenv("QIMO_DAYS_AHEAD", "3"))
    booking_core.START_DELAY_SECONDS = int(
        os.getenv("QIMO_START_DELAY_SECONDS", "0")
    )
    booking_core.START_AT = os.getenv("QIMO_START_AT", "").strip()
    booking_core.MAX_WORKERS = max(
        1, int(os.getenv("QIMO_MAX_WORKERS", "4"))
    )
    booking_core.ROUND_INTERVAL_SECONDS = float(
        os.getenv("QIMO_ROUND_INTERVAL_SECONDS", "1")
    )
    booking_core.LOGIN_LEAD_SECONDS = max(
        0, int(os.getenv("QIMO_LOGIN_LEAD_SECONDS", "300"))
    )
    booking_core.AVAILABILITY_QUERY_INTERVAL = max(
        2, float(os.getenv("QIMO_AVAILABILITY_QUERY_INTERVAL", "2"))
    )


def _candidate_key(candidate):
    return (
        candidate['site']['uuid'],
        candidate['start_time'],
        candidate['end_time'],
    )


def _next_candidate(candidates, previous_key):
    """在最新查询结果中，优先尝试上次失败场地之后的组合。"""
    if previous_key is not None:
        for index, candidate in enumerate(candidates):
            if _candidate_key(candidate) == previous_key:
                return candidates[(index + 1) % len(candidates)]
    return candidates[0]


def run_booking():
    """在有限的时间内查询并提交预约。"""
    core = booking_core
    requested_sites = core.choose_requested_site_names()
    selected_times = core.choose_requested_times()
    start_datetime = core.get_start_datetime()
    reserve_date = (
        start_datetime.date() + timedelta(days=core.DAYS_AHEAD)
    ).strftime('%Y-%m-%d')
    login_datetime = start_datetime - timedelta(seconds=core.LOGIN_LEAD_SECONDS)

    print(
        '\n预约设置：'
        f"\n  场地：{', '.join(requested_sites)}"
        f"\n  时段：{', '.join(f'{begin}-{end}' for begin, end in selected_times)}"
        f'\n  开抢：{start_datetime:%Y-%m-%d %H:%M:%S}'
        f'\n  预约日期：{reserve_date}'
    )
    if login_datetime > datetime.now():
        print(f'脚本将在 {login_datetime:%H:%M:%S} 开始获取登录凭证。')
        core.wait_until(login_datetime)
    print('\n正在登录并提前准备场馆信息……')
    token = core.get_login_token()
    context = core.load_scene_context(token, interactive=False)
    core.wait_until(start_datetime)
    print(f'\n到达开抢时间：{datetime.now():%Y-%m-%d %H:%M:%S}')

    stop_event = threading.Event()
    submit_lock = threading.Lock()
    cache_lock = threading.Lock()
    form_cache = {}
    previous_key = None
    attempt = 0
    busy_count = 0
    deadline = time.monotonic() + 180
    while not stop_event.is_set() and time.monotonic() < deadline:
        candidates = core.wait_for_target_candidates(
            token, context, reserve_date, set(requested_sites), selected_times, deadline
        )
        if not candidates or time.monotonic() >= deadline:
            break
        candidate = _next_candidate(candidates, previous_key)
        previous_key = _candidate_key(candidate)
        attempt += 1
        site_name = candidate['site'].get('siteName') or candidate['site'].get('name')
        print(f'第 {attempt} 次提交：{site_name}；本次查询到 {len(candidates)} 个目标组合。')
        try:
            core.reserve_one(
                token, candidate, stop_event, submit_lock, form_cache, cache_lock,
                raise_busy=True,
            )
        except core.ReservationBusy:
            busy_count += 1
            if busy_count == 3:
                raise SystemExit("网站连续 3 次提示预约人数过多，已停止。")
            delay = busy_count * 5
            remaining = deadline - time.monotonic()
            if remaining <= delay:
                break
            print(f"网站提示预约人数过多，等待 {delay} 秒后重新查询。")
            time.sleep(delay)
            continue
        busy_count = 0
        if not stop_event.is_set():
            print('提交未成功，等待后重新查询最新场次。')
            remaining = deadline - time.monotonic()
            time.sleep(max(0, min(core.AVAILABILITY_QUERY_INTERVAL, remaining)))
    if not stop_event.is_set():
        raise SystemExit("本轮查询和提交时间已用完，已停止。")
    print('\n已预约成功，停止后续查询和提交。')


def main():
    configure_core()
    if not SIGN_KEY:
        raise SystemExit("请先设置已获授权的 QIMO_SIGN_KEY。")
    if not booking_core.MEMBER_UUID:
        booking_core.MEMBER_UUID = input(
            "请输入场馆系统为当前账号分配的预约人编号（QIMO_MEMBER_UUID），回车退出："
        ).strip()
        if not booking_core.MEMBER_UUID:
            raise SystemExit("缺少预约人编号，已停止。")
    try:
        run_booking()
    except booking_core.ReservationUserNotFound as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
