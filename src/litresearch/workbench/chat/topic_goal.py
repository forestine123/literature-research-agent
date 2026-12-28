"""初始页默认选题。只从用户本轮明确指令切换闲聊，助手历史回复不参与授权。"""

import re

from .topic_form import TopicInput

_FREE = re.compile(
    r"(?:闲聊|随便聊|自由聊|自由对话|普通聊天|日常聊天|纯聊天|只想聊天|聊点别的|题外话|与选题无关)"
    r"|(?:先|暂时)?(?:不谈|不聊|不做|抛开|跳过)(?:论文)?选题"
    r"|(?:只|单纯)(?:想|需要|要)?(?:听|请你|给我|帮我)?(?:科普|讲解|解释|翻译|聊天)"
)
_READ_ONLY = re.compile(
    r"(?:不(?:要|用|必|许|想)|别|暂不|先不|禁止).{0,6}(?:填|改|动|写入|更新|设置|替换)"
    r"|(?:只(?:要|想|需)?|先)(?:给(?:我)?(?:候选|建议)|聊聊|讨论|分析|比较|对比)"
)
_CORRECTION = re.compile(
    r"(?:我(?:想|需要|要|说|指|问)的?是?|请|帮我|给我|直接|重新|要|想要|需要|做|去|的是|一个|几个|具体的?)*"
    r"(?:论文|毕业论文|研究)?(?:选题|拟题|题目|题名|标题)(?:啊|呀|呢|吧|才对)?"
)


def free_chat(text: str) -> bool:
    text = re.sub(r"\s+", "", text)
    if re.search(
        r"(?:别|不要|不用|停止|结束|退出|不想|不是)(?:再|和我|继续)?(?:闲聊|随便聊|自由聊|聊天|科普)",
        text,
    ):
        return False
    if re.search(
        r"(?:研究|分析|调研|关于|针对|基于|比较|优化|设计|做|想了解|论文).{0,8}(?:闲聊|自由对话|聊天)(?:机器人|模型|系统|场景|语料|数据|功能|对话|能力|助手|研究|选题)",
        text,
    ):
        return False
    return bool(_FREE.search(text))


def selection_context(draft: TopicInput) -> dict:
    """保留原始研究愿望，避免把旧回答中的一个例子误当成用户选定的方向。"""
    text = re.sub(r"\s+", "", draft.content).strip("，。！？!?,.")
    previous = [
        t.content
        for t in draft.history
        if t.role == "user"
        and not free_chat(t.content)
        and not _CORRECTION.fullmatch(t.content.strip("，。！？!?,."))
    ]
    correction = bool(_CORRECTION.fullmatch(text))
    original = previous[-1] if correction and previous else ""
    return {
        "current_direction": original or draft.topic or draft.focus or draft.content,
        "resume_selection": correction
        and bool(previous or draft.topic or draft.focus or draft.conversation_summary),
        "discussion_only": bool(_READ_ONLY.search(text)),
        "user_requests": previous[-3:],
    }


# 选题授权和检索设置分开。表达偏好、改进候选和采用候选是不同的操作。
# “换一个”“再选两个”中的数量不能当作上一轮的候选序号。
_ORDINAL = r"(?:第[一二三123](?:个|项|种|题|条|篇)?(?:方案|方向|选题|题目)?|[123])"
_CHOICE = rf"(?:{_ORDINAL}|首选|(?:你)?推荐的(?:那个)?|这个|这一个|它|刚才那个)"
_ADOPT = re.compile(
    rf"(?:选用|采用|就选|选定|确定用|就用|就要|就定|定为|定下|换成|换|按|选|用){_CHOICE}(?:吧|了|来写|来|写|进行|为题|做|填入|填)?(?:$|[，,。！!、]|并|然后|同时)"
    rf"|{_CHOICE}(?:就行|可以了|就好|就它了|定了|确认了|填上|填入|作为题目)$"
    r"|(?:帮我|直接|你来|由你|你帮我|替我)(?:选好|选定|定好|决定|做主|拍板|确定一个)"
)
_WRITE = re.compile(
    r"(?:填入|填到|填上|填写|填好|回填|填进|填一?下|写入|写到左|应用到|设置为|设为|定为)"
    r"|(?:题目|选题|主题|标题|题名|关注点|研究重点)(?:就用|用|定为|改为|改成|换成|设为|填|写成)"
    r"|(?:修改|更改|调整|更新|换掉|替换|只改)(?:左[侧边]的?)?(?:题目|选题|主题|标题|题名|关注点|研究重点)"
)
_SETTINGS = re.compile(
    r"(?:最多|上限|数量|篇数|文献数|只用|仅用|只查|只搜|只选|来源|检索范围|年份|时间范围|时间段|排除|全文|附件|勾选|取消选择|只保留|调整参数|配满|配置)"
    r"|(?:近|过去|最近)[一二三四五六七八九十\d]+年|(?:19|20)\d\d年?|[一二三四五六七八九十\d]+篇"
)


def write_permissions(text: str) -> dict:
    """写权限只来自当前用户指令。保守区分题名、参数与整表代填。"""
    text = re.sub(r"\s+", "", text).strip("，。！!,.")
    blocked = _READ_ONLY.search(text) or re.search(
        r"能不能|可以吗|合适吗|怎么样|如何|[?？]$|不(?:选|用|要|想|采用)|别选|别用"
        r"|(?:如果|假如|假设|是否|要是).{0,5}(?:用|选|采用|换|填)|(?:之后|以后|等我|确认后).{0,8}(?:填|改|写入)",
        text,
    )
    whole = not blocked and bool(
        re.search(
            r"(?:全部|都|完整|一并|所有|整[个张]|帮我|替我|其他设置|所有参数).{0,6}(?:填好|配好|设置好|选好|做主)|你来做主",
            text,
        )
    )
    settings = bool(_SETTINGS.search(text)) and bool(
        re.search(
            r"填|设为|设置|调整|改|换|配|排除|勾选|只(?:用|查|搜|选|保留)|仅(?:用|查|选)|最多|限制|取消选择|加上|去掉|限定|选中|范围定|^(?:近|过去|最近).{1,4}年$",
            text,
        )
    )
    named = re.search(
        r"题目|选题|题名|标题|主题|关注点|左[侧边]|第[一二三123](?:个|项|种)|首选", text
    )
    topic = bool(
        _ADOPT.search(text)
        or re.fullmatch(r"就(?:是)?(?:这个|它|这题|这个方向)(?:了|吧)?", text)
        or (_WRITE.search(text) and (named or not settings))
        or (settings and re.match(r"^(?:就)?第[一二三123](?:个|项)[，,、]", text))
        or re.fullmatch(rf"(?:就)?(?:{_ORDINAL}|首选)(?:吧|了)?", text)
    )
    return {
        "topic": bool(whole or (not blocked and topic)),
        "settings": bool(whole or (not blocked and settings)),
        "all": bool(whole),
    }


def direct_choice(draft: TopicInput) -> int | None:
    """无附加条件的明确选择应原样采用，避免模型重写或重新搜索。"""
    text = re.sub(r"\s+", "", draft.content).strip("，。！!,.")
    match = re.fullmatch(
        rf"(?:请|帮我|直接|就)*(?:选用|采用|选定|确定用|用|要|选|按|定|换成|换)?"
        rf"({_ORDINAL}|首选)(?:吧|了|就行|就好|来|[，,]?直接填入|[，,]?填入左侧|填入|填上|填好)?",
        text,
    )
    if not match or not draft.candidates:
        return None
    mark = match[1].removeprefix("第")[0] if match[1] != "首选" else "1"
    index = int(mark) if mark.isdigit() else "一二三".index(mark) + 1
    return index if index <= len(draft.candidates) else None
