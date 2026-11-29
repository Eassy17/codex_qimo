# 气膜馆羽毛球预约

此仓库包含 Python 源码和 Windows 启动脚本。

1. 安装 Python 3.10 和 Chrome。
2. 安装依赖。在项目目录运行 `py -3.10 -m pip install -r requirements-qimo.txt`。
3. 将与本机 Chrome 兼容的 `chromedriver.exe` 放在项目根目录。
4. 在启动脚本的同一终端中设置个人配置。

| 变量 | 用途 |
| --- | --- |
| `QIMO_USERNAME` | 自己的场馆登录账号 |
| `QIMO_PASSWORD` | 自己的场馆登录密码 |
| `QIMO_MEMBER_UUID` | 自己在场馆系统中的预约人编号 |
| `QIMO_SIGN_KEY` | 已获授权的场馆接口签名配置 |

运行 `.\run_qimo_auto_portable.cmd --login-only` 可单独测试登录。
运行 `.\run_qimo_auto_portable.cmd` 进入气膜馆预约设置。
