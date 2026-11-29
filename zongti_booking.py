"""定时抢预约清华大学综合体育馆羽毛球场地。

先在本地输入场地、时段和开抢时间；脚本会在开抢前登录，
并且只在到达开抢时间后查询新放出的场次并立即提交预约。
"""

import concurrent.futures
import os
import threading
import time
from datetime import datetime, timedelta

from zongti_api import ReservationBusy, ReservationUserNotFound, request_json, solve_captcha
from zongti_auth import get_login_token


SCENE_UUID = "d0c855def3b74cb19eb71b10c4afb50b"
SCENE_USE_TYPE = "SPORT_GROUP"

MEMBER_UUID = os.getenv("ZONGTI_MEMBER_UUID", "").strip()

DAYS_AHEAD = int(os.getenv("ZONGTI_DAYS_AHEAD", "3"))
START_DELAY_SECONDS = int(os.getenv("ZONGTI_START_DELAY_SECONDS", "0"))
START_AT = os.getenv("ZONGTI_START_AT", "").strip()
MAX_WORKERS = max(1, int(os.getenv("ZONGTI_MAX_WORKERS", "4")))
ROUND_INTERVAL_SECONDS = float(os.getenv("ZONGTI_ROUND_INTERVAL_SECONDS", "1"))
LOGIN_LEAD_SECONDS = max(0, int(os.getenv("ZONGTI_LOGIN_LEAD_SECONDS", "300")))
AVAILABILITY_QUERY_INTERVAL = max(
    0.05, float(os.getenv("ZONGTI_AVAILABILITY_QUERY_INTERVAL", "0.2"))
)

COURT_NUMBERS = tuple(range(1, 15))
BASE_TIME_OPTIONS = (
    ("08:00", "10:00"),
    ("10:00", "12:00"),
    ("12:00", "14:00"),
    ("14:00", "16:00"),
    ("16:00", "18:00"),
    ("18:00", "20:00"),
    ("20:00", "22:00"),
)
EXTENDED_TIME_OPTIONS = BASE_TIME_OPTIONS + (
    ("18:30", "20:30"),
    ("20:30", "22:30"),
    ("11:30", "13:00"),
)
QIMO_TIME_OPTIONS = BASE_TIME_OPTIONS + (("11:30", "13:00"),)
TIME_OPTIONS = EXTENDED_TIME_OPTIONS


def choose_item(items, label_keys, title, interactive=True):
    if not items:
        raise RuntimeError(f"网站没有返回可用的{title}")
    if len(items) == 1 or not interactive:
        if not interactive and len(items) > 1:
            label = next(
                (
                    items[0].get(key)
                    for key in label_keys
                    if items[0].get(key)
                ),
                items[0].get("uuid"),
            )
            print(f"{title}自动选择网站返回的第一项：{label}")
        return items[0]

    print(f"\n请选择{title}：")
    for index, item in enumerate(items, 1):
        label = next((item.get(key) for key in label_keys if item.get(key)), item.get("uuid"))
        print(f"{index}：{label}")
    raw = input("输入序号（直接回车默认 1）：").strip() or "1"
    try:
        selected_index = int(raw)
        if selected_index < 1 or selected_index > len(items):
            raise IndexError
        return items[selected_index - 1]
    except (ValueError, IndexError) as exc:
        raise ValueError(f"{title}序号无效：{raw}") from exc


def load_scene_context(token, interactive=False):
    scene_data = request_json(
        "GET",
        "/api/site/scene/sameLevel",
        token=token,
        params={"uuid": SCENE_UUID},
    )
    scene_list = scene_data.get("siteSceneList", [])
    scene = next((item for item in scene_list if item.get("uuid") == SCENE_UUID), None)
    if not scene:
        raise RuntimeError("登录账号当前看不到“综体羽毛球”预约场景")

    use_flag = {"NORMAL": 1, "SPORT_GROUP": 2, "SPORT_PERSON": 4}[SCENE_USE_TYPE]
    if not (int(scene.get("sceneUseType") or 0) & use_flag):
        raise RuntimeError(f"综体羽毛球当前不支持预约类型：{SCENE_USE_TYPE}")

    dev_kinds = request_json(
        "GET",
        "/api/site/devKind/list",
        token=token,
        params={"uuid": SCENE_UUID},
    )
    dev_kind = choose_item(
        dev_kinds,
        ("devKindName", "kindName"),
        "场地规格",
        interactive=interactive,
    )

    floors = request_json(
        "GET",
        "/api/site/chooseByType",
        token=token,
        params={"sceneUuid": SCENE_UUID, "siteType": "BUILDING"},
    )
    floor = choose_item(
        floors,
        ("siteName", "name", "buildingName"),
        "区域/楼层",
        interactive=interactive,
    )

    rooms = request_json(
        "GET",
        "/api/site/chooseByType",
        token=token,
        params={
            "siteUuid": floor["uuid"],
            "sceneUuid": SCENE_UUID,
            "siteType": "ROOM",
        },
    )
    if len(rooms) <= 1 and rooms:
        class_type_enum = "ROOM"
        class_type_uuid = rooms[0]["uuid"]
    else:
        # 与网站一致：房间多于一个时先按楼层查询全部场地。
        class_type_enum = "BUILDING"
        class_type_uuid = floor["uuid"]

    return {
        "scene": scene,
        "dev_kind": dev_kind,
        "class_type_enum": class_type_enum,
        "class_type_uuid": class_type_uuid,
    }


def load_available_sites(token, context, reserve_date):
    data = request_json(
        "POST",
        "/api/reserve/current/page",
        token=token,
        json_data={
            "sceneUuid": SCENE_UUID,
            "resvKind": "CURRENT_RESERVE",
            "devKindUuid": context["dev_kind"]["uuid"],
            "siteType": context["scene"]["relatedType"],
            "searchValue": "",
            "siteKindId": "",
            "classTypeEnum": context["class_type_enum"],
            "classTypeUuid": context["class_type_uuid"],
            "reserveDate": reserve_date,
            "sceneUseType": SCENE_USE_TYPE,
            "pageSize": 999,
            "pageNum": 1,
        },
    )
    return [site for site in data if _is_available(site)]


def _is_available(item):
    status = item.get("reserveStatus") or {}
    if "reserveStatus" in status:
        return status["reserveStatus"] == "Y"
    return status.get("code") not in {40100060, 401000137}


def choose_requested_times():
    print("\n预约时段：")
    for index, (begin_time, end_time) in enumerate(TIME_OPTIONS, 1):
        print(f"{index}：{begin_time}-{end_time}")
    options = {str(index): option for index, option in enumerate(TIME_OPTIONS, 1)}
    options.update({f"{begin}-{end}": (begin, end) for begin, end in TIME_OPTIONS})
    while True:
        raw = input("请输入时段序号或时间范围（例如 7 或 20:00-22:00），多个用逗号分隔：")
        values = raw.replace("，", ",").split(",")
        try:
            selected = [options[value.strip()] for value in values]
        except KeyError as exc:
            print(f"时段无效：{exc.args[0] or '未输入'}。请按上面的列表重新输入。")
            continue
        return list(dict.fromkeys(selected))


def choose_requested_site_names():
    print("\n综合体育馆羽毛球场地：羽1 至 羽14")
    raw = input(
        "请输入场地编号，多个用英文逗号分隔（例如 14 或 12,13,14）："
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
        raise ValueError(f"场地序号无效：{raw}") from exc
    if not selected:
        raise ValueError("至少选择一个场地")
    return selected


def get_start_datetime():
    if START_DELAY_SECONDS > 0:
        return datetime.now() + timedelta(seconds=START_DELAY_SECONDS)

    raw = START_AT or input(
        "\n开抢时间（HH:MM:SS 或 YYYY-MM-DD HH:MM:SS，"
        "直接回车默认下一个 08:00:00）："
    ).strip()
    if not raw:
        now = datetime.now()
        next_release = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if next_release <= now:
            next_release += timedelta(days=1)
        return next_release

    formats = ("%Y-%m-%d %H:%M:%S", "%H:%M:%S", "%H:%M")
    parsed = None
    for date_format in formats:
        try:
            parsed = datetime.strptime(raw, date_format)
            if date_format in ("%H:%M:%S", "%H:%M"):
                now = datetime.now()
                parsed = parsed.replace(
                    year=now.year,
                    month=now.month,
                    day=now.day,
                )
                if parsed <= now:
                    parsed += timedelta(days=1)
            break
        except ValueError:
            continue
    if parsed is None:
        raise ValueError(f"无法识别开始时间：{raw}")
    if parsed < datetime.now():
        raise ValueError("开始时间已经过去，请重新运行并输入未来时间")
    return parsed


def wait_until(target_time):
    while True:
        remaining = (target_time - datetime.now()).total_seconds()
        if remaining <= 0:
            return
        # if remaining > 60:
        #     print(f"距离开始预约还有约 {int(remaining // 60)} 分钟。")
        time.sleep(min(remaining, 60))


def normalize_date(value, fallback):
    text = str(value or "").replace("-", "")
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return fallback


def build_candidates(sites, selected_times, reserve_date):
    candidates = []
    for site in sites:
        for begin_time, end_time in selected_times:
            session = next(
                (
                    item
                    for item in (site.get("sessionVo") or [])
                    if item.get("beginTime") == begin_time
                    and item.get("endTime") == end_time
                    and _is_available(item)
                ),
                None,
            )
            if not session:
                continue
            candidates.append(
                {
                    "site": site,
                    "session": session,
                    "start_time": (
                        f"{normalize_date(session.get('beginDate'), reserve_date)} "
                        f"{begin_time}:00"
                    ),
                    "end_time": (
                        f"{normalize_date(session.get('endDate'), reserve_date)} "
                        f"{end_time}:00"
                    ),
                }
            )
    return candidates


def wait_for_target_candidates(
    token,
    context,
    reserve_date,
    requested_site_names,
    selected_times,
):
    """到点后持续轮询目标场地，直到场次放出或用户手动停止。"""
    last_message_time = 0.0
    last_error = None

    while True:
        try:
            sites = load_available_sites(token, context, reserve_date)
            target_sites = [
                site
                for site in sites
                if (site.get("siteName") or site.get("name"))
                in requested_site_names
            ]
            candidates = build_candidates(
                target_sites, selected_times, reserve_date
            )
            if candidates:
                return candidates
            last_error = None
        except Exception as exc:
            # 放场瞬间偶发网络或接口错误时继续快速重试。
            last_error = exc

        now = time.monotonic()
        if now - last_message_time >= 2:
            if last_error:
                print(f"查询暂时失败，正在继续重试：{last_error}")
            else:
                print("目标场次尚未出现，正在继续查询……")
            last_message_time = now
        time.sleep(AVAILABILITY_QUERY_INTERVAL)


def get_deploy_uuid(token, form_uuid, cache, cache_lock):
    if not form_uuid:
        return ""
    with cache_lock:
        if form_uuid in cache:
            return cache[form_uuid]
    brief = request_json(
        "GET",
        f"/workflow/process/brief/{form_uuid}",
        token=token,
    )
    deploy_uuid = (brief or {}).get("deployUuid", "")
    with cache_lock:
        cache[form_uuid] = deploy_uuid
    return deploy_uuid


def reserve_one(
    token,
    candidate,
    stop_event,
    submit_lock,
    form_cache,
    cache_lock,
    *,
    raise_busy=False,
):
    if stop_event.is_set():
        return None

    site = candidate["site"]
    session = candidate["session"]
    form_uuid = (site.get("formRuleVo") or {}).get("formUuid", "")

    try:
        captcha = solve_captcha()
        deploy_uuid = get_deploy_uuid(
            token, form_uuid, form_cache, cache_lock
        )

        payload = {
            "sceneUuid": SCENE_UUID,
            "sceneUseType": session.get("sceneUseType") or SCENE_USE_TYPE,
            "siteUuid": site["uuid"],
            "siteType": site.get("siteType") or "DEV",
            "reserveTime": [
                {
                    "startTime": candidate["start_time"],
                    "endTime": candidate["end_time"],
                }
            ],
            "siteSessionReserve": [
                {
                    "sessionDetailUuid": session["uuid"],
                    "reserveTime": {
                        "startTime": candidate["start_time"],
                        "endTime": candidate["end_time"],
                    },
                }
            ],
            "resvMember": [MEMBER_UUID],
            "resvKind": "CURRENT_RESERVE",
            "payType": "PAY_ONLINE",
            "purchaseUuid": "",
            "formParam": {
                "formId": form_uuid,
                "deployUuid": deploy_uuid,
                "variables": {},
                "chooseCandidates": {},
            },
            "captcha": captcha,
        }

        # 滑块可以并行准备，但最终提交串行，避免一次产生多个成功订单。
        with submit_lock:
            if stop_event.is_set():
                return None
            reserve_result = request_json(
                "POST",
                "/api/reserve/addReserve",
                token=token,
                json_data=payload,
            )
            resv_ids = (reserve_result or {}).get("resvIds") or []
            if not resv_ids:
                raise RuntimeError("预约接口成功，但没有返回预约记录编号")
            order_result = request_json(
                "POST",
                "/resv/order/check",
                token=token,
                json_data={
                    "resvUuidList": resv_ids,
                    "userId": MEMBER_UUID,
                },
            )
            stop_event.set()
            site_name = site.get("siteName") or site.get("name") or site["uuid"]
            print(
                f"\n预约成功：{site_name}，"
                f"{candidate['start_time']} 至 {candidate['end_time']}"
            )
            if (order_result or {}).get("orderGenerated"):
                print("待支付订单已生成，请及时到个人中心完成支付。")
            return {
                "reservation": reserve_result,
                "order": order_result,
            }
    except ReservationUserNotFound:
        stop_event.set()
        raise
    except Exception as exc:
        if raise_busy and isinstance(exc, ReservationBusy):
            raise
        site_name = site.get("siteName") or site.get("name") or site.get("uuid")
        print(
            f"预约未成功：{site_name} "
            f"{candidate['start_time'][11:16]}-{candidate['end_time'][11:16]}，"
            f"{exc}"
        )
        return None


def main():
    if not MEMBER_UUID:
        raise SystemExit("请设置当前账号的 ZONGTI_MEMBER_UUID。")
    # 所有选择都在登录前完成，避免放场后还停在人工输入环节。
    requested_site_names = choose_requested_site_names()
    selected_times = choose_requested_times()
    start_datetime = get_start_datetime()
    reserve_date = (
        start_datetime.date() + timedelta(days=DAYS_AHEAD)
    ).strftime("%Y-%m-%d")
    login_datetime = start_datetime - timedelta(seconds=LOGIN_LEAD_SECONDS)

    print(
        "\n预约设置："
        f"\n  场地：{', '.join(requested_site_names)}"
        f"\n  时段：{', '.join(f'{begin}-{end}' for begin, end in selected_times)}"
        f"\n  开抢：{start_datetime:%Y-%m-%d %H:%M:%S}"
        f"\n  预约日期：{reserve_date}"
    )
    if login_datetime > datetime.now():
        print(f"脚本将在 {login_datetime:%H:%M:%S} 自动登录。")
        wait_until(login_datetime)

    print("\n正在登录并提前准备场馆信息……")
    token = get_login_token()
    context = load_scene_context(token, interactive=False)

    # 严格等到开抢时间后，才访问场次查询接口。
    wait_until(start_datetime)
    print(f"\n到达开抢时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
    stop_event = threading.Event()
    submit_lock = threading.Lock()
    cache_lock = threading.Lock()
    form_cache = {}

    round_number = 0
    while not stop_event.is_set():
        candidates = wait_for_target_candidates(
            token,
            context,
            reserve_date,
            set(requested_site_names),
            selected_times,
        )
        round_number += 1
        print(
            f"查到 {len(candidates)} 个目标组合，"
            f"开始第 {round_number} 轮提交……"
        )
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=MAX_WORKERS
        ) as executor:
            futures = [
                executor.submit(
                    reserve_one,
                    token,
                    candidate,
                    stop_event,
                    submit_lock,
                    form_cache,
                    cache_lock,
                )
                for candidate in candidates
            ]
            for future in concurrent.futures.as_completed(futures):
                future.result()
        if not stop_event.is_set():
            print("本轮提交未成功，重新查询最新场次后继续尝试……")
            time.sleep(ROUND_INTERVAL_SECONDS)

    print("\n已预约成功，停止后续查询和提交。")


if __name__ == "__main__":
    main()
