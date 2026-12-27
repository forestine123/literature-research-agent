"""DeepSeek Search API。只将检索词交给搜索端点，选题可引用网页，正式调研只使用回查核验后的学术题录。"""

from urllib.parse import urlsplit

import httpx

from ..model import ModelError
from ..schemas import Provider, Settings

SEARCH_URL = "https://api.deepseek.com/v1/tools/search"


def is_official(provider: Provider) -> bool:
    return provider.base_url.rstrip("/") in {
        "https://api.deepseek.com",
        "https://api.deepseek.com/v1",
        "https://api.deepseek.com/anthropic",
        "https://api.deepseek.com/anthropic/v1",
    }


def search_provider(settings: Settings) -> Provider | None:
    """先用用户指定的服务，其次为官方对话配置或已有的官方凭据。"""
    if not settings.web_search_enabled:
        return None
    if settings.web_search_provider:
        candidates = [settings.providers[settings.web_search_provider]]
    else:
        chat = settings.agents.get("chat", settings.agents["analyse"])
        candidates = [settings.providers[chat], *settings.providers.values()]
    for provider in candidates:
        if is_official(provider) and provider.api_key and provider.api_key != "********":
            return provider
    return None


def clean_results(data: dict, limit: int = 6) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ModelError("DeepSeek 搜索返回格式异常，请稍后重试。")
    sources, seen = [], set()
    for row in data["results"]:
        if not isinstance(row, dict):
            continue
        url, title, summary = (
            row.get("url"),
            row.get("title"),
            row.get("summary") or row.get("snippet"),
        )
        if not all(isinstance(v, str) and v.strip() for v in (url, title, summary)):
            continue
        try:
            parsed = urlsplit(url)
            _ = parsed.port
        except ValueError:
            continue
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.hostname
            or parsed.username is not None
            or any(c.isspace() or ord(c) < 32 for c in url)
            or "\\" in url
            or parsed._replace(fragment="") in seen
        ):
            continue
        seen.add(parsed._replace(fragment=""))
        sources.append(
            {
                "id": len(sources) + 1,
                "title": title.strip()[:280],
                "url": url,
                "date": str(row.get("date") or "")[:30],
                "summary": summary.strip()[:900],
            }
        )
        if len(sources) == limit:
            break
    if not sources:
        raise ModelError("没有检索到可用网页。")
    return sources


async def search_web(
    provider: Provider, query: str, transport=None, *, limit: int = 6
) -> list[dict]:
    if not is_official(provider) or not provider.api_key:
        raise ModelError("请为联网搜索指定 DeepSeek 官方服务。")
    try:
        async with httpx.AsyncClient(
            transport=transport, timeout=min(30, provider.timeout), follow_redirects=False
        ) as client:
            response = await client.post(
                SEARCH_URL,
                headers={"Authorization": "Bearer " + provider.api_key},
                json={
                    "type": "text",
                    "query": query,
                    "count": max(10, limit),
                    "need_content": False,
                },
            )
            response.raise_for_status()
            return clean_results(response.json(), limit)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        reason = {401: "密钥无效", 402: "余额不足", 403: "无搜索权限", 429: "请求过于频繁"}.get(
            code, "服务暂不可用"
        )
        raise ModelError(f"DeepSeek 搜索失败（HTTP {code}），{reason}。") from None
    except (httpx.RequestError, ValueError):
        raise ModelError("DeepSeek 搜索连接失败或响应无效，请检查网络和服务配置。") from None
