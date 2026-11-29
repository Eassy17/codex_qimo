"""气膜馆羽毛球预约接口入口。"""

# 网站签名和滑块协议在各场馆之间相同，复用现有稳定实现。
from zongti_api import request_json, solve_captcha


__all__ = ["request_json", "solve_captcha"]
