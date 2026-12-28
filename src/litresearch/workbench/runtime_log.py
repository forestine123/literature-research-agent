"""控制台与文件只记录运行状态，不写请求正文、配置或服务返回值。"""

import logging
import time
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

log = logging.getLogger("litresearch.workbench.runtime")


LABELS = {
    "search": "文献检索",
    "read": "阅读提取",
    "analyse": "综合分析",
    "outline": "章节大纲",
    "write": "写作核验",
    "stage": "开始",
    "running": "运行中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "paused": "已暂停",
    "cancelling": "正在停止",
    "interrupted": "已中断",
    "retry": "正在重试",
    "fallback": "切换备用服务",
}


def label(key: str) -> str:
    return LABELS.get(key, key)


def configure_log(root: Path) -> None:
    directory = root / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    log.propagate = False
    for handler in log.handlers[:]:
        log.removeHandler(handler)
        handler.close()
    for handler in (
        logging.StreamHandler(),
        RotatingFileHandler(
            directory / "workbench.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        ),
    ):
        handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(handler)


def announce_ready(url: str, open_page: bool, console: bool = False) -> None:
    """等静态页面和本机接口都能访问后，再交给默认浏览器。"""
    opener = build_opener(ProxyHandler({}))
    for _ in range(80):
        try:
            with opener.open(url + "/api/health", timeout=1) as health:
                if health.status != 200:
                    continue
            with opener.open(url, timeout=2) as page:
                if page.headers.get_content_type() != "text/html":
                    log.warning("前端尚未构建，请在 frontend 目录执行 npm run build")
                    return
        except OSError:
            time.sleep(0.25)
            continue
        controls = "按 Q、Ctrl+C 或关闭主窗口停止服务" if console else "Ctrl+C 停止服务"
        log.info("工作台已就绪  %s  ·  %s", url, controls)
        if open_page and not webbrowser.open(url):
            log.warning("无法打开默认浏览器，请手动访问 %s", url)
        return
    log.warning("启动检查超时，请检查上面的服务日志")
