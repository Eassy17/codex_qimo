"""综合体育馆预约：接口签名、滑块验证和通用请求。"""

import base64
import hashlib
import json
import os
import random
import sys
import time
import uuid
from io import BytesIO
from pathlib import Path

VERSION_PACKAGES = Path(__file__).with_name(
    f".zongti_packages_py{sys.version_info.major}{sys.version_info.minor}"
)
LEGACY_PACKAGES = Path(__file__).with_name(".zongti_packages")
if VERSION_PACKAGES.exists():
    sys.path.insert(0, str(VERSION_PACKAGES))
elif sys.version_info[:2] == (3, 12) and LEGACY_PACKAGES.exists():
    sys.path.insert(0, str(LEGACY_PACKAGES))

import ddddocr
import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from PIL import Image


API_BASE = "https://www.sports.tsinghua.edu.cn/venue/site"
APP_ID = "1497016617475903488"
SIGN_KEY = os.getenv("QIMO_SIGN_KEY", "").strip()
REQUEST_TIMEOUT = 20
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CAPTCHA_CLIENT_UID = f"slider-{uuid.uuid4()}"


def get_signed_params():
    if not SIGN_KEY:
        raise RuntimeError("请先设置已获授权的 QIMO_SIGN_KEY。")
    chars = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz0123456789"
    nonce = "".join(random.choice(chars) for _ in range(32))
    timestamp = int(time.time() * 1000)
    raw = (
        f"appId={APP_ID}&nonce={nonce}&timeStamp={timestamp}&key={SIGN_KEY}"
    )
    return {
        "appId": APP_ID,
        "timeStamp": timestamp,
        "nonce": nonce,
        "sign": hashlib.md5(raw.encode("utf-8")).hexdigest(),
    }


def build_headers(token=None):
    headers = {
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "language-set": "CN",
        "origin": "https://www.sports.tsinghua.edu.cn",
        "referer": "https://www.sports.tsinghua.edu.cn/venue/index.html",
        "user-agent": USER_AGENT,
        "x-api-version": "2.0.0",
    }
    if token:
        headers["token"] = token
    return headers


class ReservationUserNotFound(RuntimeError):
    """网站在创建预约时找不到用户。"""


class ReservationBusy(RuntimeError):
    """网站暂时无法处理预约提交。"""


def request_json(method, path, token=None, params=None, json_data=None):
    query = get_signed_params()
    if params:
        query.update(params)
    response = requests.request(
        method,
        API_BASE + path,
        params=query,
        headers=build_headers(token),
        json=json_data,
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") != 0:
        message = str(result.get("message", result))
        if path == "/api/reserve/addReserve":
            if "用户不存在" in message:
                raise ReservationUserNotFound("网站返回“用户不存在”。请核对当前账号的预约人编号和场馆预约资格。")
            if "当前预约人数过多" in message:
                raise ReservationBusy(message)
        raise RuntimeError(f"{path} 请求失败：{message}")
    return result.get("data")


def aes_encrypt_ecb(text, key):
    cipher = AES.new(key.encode("utf-8"), AES.MODE_ECB)
    encrypted = cipher.encrypt(pad(text.encode("utf-8"), AES.block_size))
    return base64.b64encode(encrypted).decode("ascii")


def _image_bytes(base64_text):
    if base64_text.startswith("data:image"):
        base64_text = base64_text.split(",", 1)[1]
    return base64.b64decode(base64_text)


def _solve_captcha_once():
    params = get_signed_params()
    get_response = requests.post(
        API_BASE + "/system/captcha/drag/get",
        params=params,
        headers=build_headers(),
        json={
            "captchaType": "blockPuzzle",
            "clientUid": CAPTCHA_CLIENT_UID,
            "ts": params["timeStamp"],
        },
        timeout=REQUEST_TIMEOUT,
    )
    get_response.raise_for_status()
    get_result = get_response.json()
    get_success = (
        get_result.get("code") == 0
        or get_result.get("repCode") == "0000"
        or get_result.get("success") is True
    )
    if not get_success or not get_result.get("repData"):
        raise RuntimeError(f"获取滑块失败：{get_result.get('message', get_result)}")

    rep_data = get_result["repData"]
    piece_image = _image_bytes(rep_data["jigsawImageBase64"])
    original_image = _image_bytes(rep_data["originalImageBase64"])
    detector = ddddocr.DdddOcr(det=False, ocr=False, show_ad=False)
    match = detector.slide_match(
        piece_image,
        original_image,
        simple_target=False,
    )
    # ddddocr 1.6 返回模板中心坐标，旧版返回左上角和右下角。
    # 网站需要模板左边缘的滑动距离。
    with Image.open(BytesIO(piece_image)) as image:
        target = match["target"]
        if len(target) >= 4:
            x_value = int(target[0])
        else:
            x_value = int(match["target_x"] - image.width // 2)
    point_text = json.dumps({"x": x_value, "y": 5}, separators=(",", ":"))

    check_response = requests.post(
        API_BASE + "/system/captcha/drag/check",
        params=get_signed_params(),
        headers=build_headers(),
        json={
            "captchaType": "blockPuzzle",
            "pointJson": aes_encrypt_ecb(point_text, rep_data["secretKey"]),
            "token": rep_data["token"],
        },
        timeout=REQUEST_TIMEOUT,
    )
    check_response.raise_for_status()
    check_result = check_response.json()
    check_success = (
        check_result.get("code") == 0
        or check_result.get("repCode") == "0000"
        or check_result.get("success") is True
    )
    if not check_success or not check_result.get("repData"):
        raise RuntimeError(f"滑块校验失败：{check_result.get('message', check_result)}")

    checked_token = check_result["repData"]["token"]
    captcha_text = f"{checked_token}---{point_text}"
    return aes_encrypt_ecb(captcha_text, rep_data["secretKey"])


def solve_captcha(max_attempts=8):
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            return _solve_captcha_once()
        except RuntimeError as exc:
            last_error = exc
            if "滑块校验失败" not in str(exc) or attempt == max_attempts:
                raise
            print(f"滑块第 {attempt} 次识别未通过，正在更换图片重试……")
    raise RuntimeError(f"滑块多次校验失败：{last_error}")
