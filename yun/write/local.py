"""Structured hints for authorized manual notes and administrator edits."""

import re
from dataclasses import replace

from .dates import event_time
from .quality import (
    clean,
    collectible,
    conversation_detail,
    direct_statement,
    explicit_body,
    personal_feeling,
    statement_text,
    transient_step,
)
from .types import Draft, Message

_SENTENCE = re.compile(r"[。；;！!\n]+|(?<!\d)\.(?=\s|$)")
_PART = re.compile(r"[，,]+")
_CORRECTION = re.compile(
    r"^(?:而是|改(?:为|成|喝|吃|用|叫|穿|喜欢)|换(?:为|成|用|喝|吃)|"
    r"(?:我)?现在(?:只|更|最|搬|住)|(?:请|以后)?叫我|我叫)"
)
_PAST = re.compile(
    r"^(?:我)?(?:以前|曾经|原来|过去|小时候|之前|从前)(?!.*(?:现在|改|换|不再))"
)
_PROFILE = (
    ("name", r"(?:我(?P<no>不)?叫|我的?(?:真名|名字|姓名)(?:是|叫)|my name is\s+)"),
    (
        "address",
        r"(?:请|以后|平时|你可以|大家|你|今后|就|都|麻烦|还是|现在|我希望|我想让|我要){0,5}(?P<no>别再?|不要再?)?(?:叫我|称呼我为?|喊我|call me\s+)",
    ),
    ("address", r"我的?(?:昵称|称呼|小名|网名)(?:是|叫)"),
    (
        "city",
        r"(?:我(?:现在|目前|已经|最近|以前|曾经|过去|原来)?|现在)(?:住在|家在|搬到了?|搬去了|定居在|居住在|常住|现居)",
    ),
    ("birthday", r"我的?生日(?:是|在)"),
    (
        "job",
        r"我(?:现在|目前)?(?:的职业是|是一名|的工作是|是(?=[\w·]{0,12}(?:工程师|程序员|老师|教师|学生|医生|护士|设计师|经理|律师|会计|厨师|作家|记者|编辑|研究员)$))",
    ),
)
_PROFILE_PATTERNS = [(key, re.compile(pattern, re.I)) for key, pattern in _PROFILE]
_NOT_A_NAME = re.compile(
    r"^(?:了|过|醒|来|住|外卖|网约车|出租车|快递|朋友|同事|他|她|你|您|大家|明天|晚上|早上)|"
    r"起床|帮我|过来|送来|去买|去接|去看|回来|接我|到场|不要|取件|打电话|发消息|吃饭|回家"
)
_PREFERENCE = re.compile(
    r"^(?:从今天起|从现在起|以后|最近|近来|这阵子)?(?:我|本人)?(?:最近|近来|这阵子|以前|过去|现在|目前|一直|平时|平常|日常|原来|曾经|从前|"
    r"通常|更|最|也|还|只|都|很|非常|特别|比较|真的|已经|以后|从今以后|又|重新|其实|并|从来){0,6}"
    r"(?P<stance>不再喜欢|不怎么喜欢|不喜欢|不爱|不再|不想再|不|讨厌|反感|"
    r"很爱|喜欢上了?|喜欢|爱好是|爱上了?|爱|迷上了?|开始喜欢|中意|偏爱|偏好|习惯|倾向于|经常|常|首选|"
    r"改为喜欢|改成喜欢|改喜欢|改回|改为|改成|改|换成|换|只)"
    r"(?P<verb>喝|吃|使用|用|穿|看|听|玩|读)?(?P<value>.+)$"
)
_INTEREST = re.compile(
    r"^(?:最近|近来|这阵子)?(?:我|本人)?(?:最近|近来|这阵子)?对(?P<value>.{1,48}?)"
    r"(?P<stance>(?:越来越|特别|很|挺|非常|比较|不太|不|没)?(?:感兴趣|有兴趣|着迷)|没兴趣)(?:了|啦|呀)?$"
)
_EN_PREF = re.compile(
    r"^i\s+(?P<stance>like|love|prefer|hate|dislike|no longer|don['’]t like|do not like|don['’]t|do not|"
    r"switched to)\s+(?:(?P<verb>drinking|drink|eating|eat|using|use)\s+)?(?P<value>.+)$",
    re.I,
)
_HABIT = re.compile(
    r"^(?:我)?(?P<stance>现在|平时|通常|一直|每天|每周|主要|日常|以后|习惯)(?:都|只)?"
    r"(?P<verb>喝|吃|使用|用|穿|看|听|玩|读)(?P<value>.+)$"
)
_DRINK = re.compile(
    r"(?:水|茶|酒|奶|豆浆|可乐|雪碧|拿铁|咖啡|美式|果汁|饮料|苏打|浓缩|"
    r"coffee|tea|milk|soda|juice|beer)$",
    re.I,
)
_FOOD = re.compile(
    r"(?:面|饭|肉|菜|蛋|饼|排|鱼|鸡|锅|食|面包|芒果|苹果|榴莲|花生|巧克力|汉堡|pizza)$",
    re.I,
)
_TOOL = re.compile(
    r"\b(?:python|rust|go|java|javascript|typescript|swift|kotlin|linux|macos|windows|vim|vscode|c\+\+|c#)$",
    re.I,
)
_LINK = (
    r"(?P<past>以前|原来|曾经|过去|之前)?"
    r"(?:现在|目前|已经|也|还|仍然|其实|并|就){0,3}"
    r"(?P<no>从来不|从不|不再|不)?(?:是|成为了?|变成了?)"
)
_RELATION = (
    re.compile(
        r"^我(?:和|跟|与)(?P<person>[\w·]{1,24}?)" + _LINK + r"(?P<role>.{1,12}?)了?$"
    ),
    re.compile(r"^(?P<person>[\w·]{1,24}?)" + _LINK + r"我的?(?P<role>.{1,12}?)了?$"),
    re.compile(
        r"^我的?(?P<role>[\u4e00-\u9fff]{1,8}?)(?:是|叫)(?P<person>[\w·]{1,24})$"
    ),
)
_ROLE = re.compile(
    r"(?:好|老|亲|新|大学|高中|初中|小学|多年|最好的)?"
    r"(?:朋友|好友|同学|同事|伙伴|搭档|室友|队友|同桌|老师|学生|邻居|亲戚|"
    r"家人|哥哥|姐姐|妹妹|弟弟|父亲|母亲|爸爸|妈妈|丈夫|妻子|爱人|"
    r"老婆|老公|伴侣|对象|男友|女友|男朋友|女朋友|闺蜜|挚友|表哥|表姐)"
)
_PLAN = re.compile(
    r"计划|打算|准备|约(?:定|好)(?:了)?|答应|承诺|预定|决定(?:要)?|安排了|"
    r"\b(?:i plan to|i promised to|i am going to)\b",
    re.I,
)
_FUTURE = re.compile(
    r"(?:明天|后天|明晚|下(?:个)?(?:周|星期|月)|明年|明早|今晚).{0,10}?(?:要|去|会|将|得|参加|完成|拜访|出发)"
)
_CANCELLED = re.compile(
    r"取消|放弃|作废|不去了|没去|没有去|没能去|未执行|没有执行|没做成|没能完成|不打算|不再计划|已撤销|cancel(?:l)?ed",
    re.I,
)
_COMPLETE = re.compile(
    r"(?:已经|已|终于)?(?:完成了?|兑现了?|办完了?|实现了?|做完了?|搞定了?)|\bfinished\b",
    re.I,
)
_UNFINISHED = re.compile(
    r"尚未|没有完成|还没|未完成|没完成|待定|尚不确定|没定|未定|没决定"
)
_TIME_WORD = re.compile(
    r"(?:今天|昨天|明天|后天|前天|下次|上次|原来|原本|本来|之前|这次|明晚|今晚|"
    r"(?:上|下|本|这)(?:个)?(?:周|月|星期|礼拜|年)[一二三四五六日天末]?|"
    r"(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]?|早上|中午|下午|晚上|上午|"
    r"[一二三四五六七八九十\d]{1,3}点(?:半)?)"
)
_IMPACT = re.compile(
    r"生日|婚礼|结婚|离婚|毕业|录取|离职|辞职|入职|纪念日|出生|去世|失去|获奖|得奖|"
    r"(?:获得|拿到|赢得|荣获|夺得).{0,18}(?:奖|冠军|奖章|名次)|第一次|终于通过|终于考上|重要的|"
    r"(?:做完|做出|制成|完成|发表|画完|写完|拍完)了?(?:我的|人生中?的?)?第一(?:只|幅|件|个|本|张|枚|座|部|首|款|支|台|篇)"
)
_WORK = re.compile(
    r"(?:我|我们|最近|目前|现在).{0,12}(?:正在|在做|在写|在学|在看|在开发|在研究|在准备|在用|正做|忙着|还在|还没解决|卡在)"
)
_EVENT = re.compile(
    r"(?:去了|去过|参加|见到|见了|聊过|讨论|解决|发布|上线|做了|做过|写了|开发了|"
    r"看了|买了|吃了|喝了|学了|学会|搬家|旅行|旅游|考了|考过|考试|爬山|跑完|"
    r"开始|结束|回到|回家|出发|出差|见面|到达|做成|做完|一起|体验了|捐给|"
    r"整理了|参观了|旁观了|取名|命名|起名|收到了|交付了|报了名|订了|送给了|"
    r"拍到(?:了|过)|拍了|拍摄了|录制了|合写[了过]|合著[了过]|创作[了过]|搬进|搬入|搬离|"
    r"领养[了过]|收养[了过]|新增了|加了.{1,24}(?:功能|支持|模块)|修复了|更新了|"
    r"\b(?:visited|attended|went to|built|started|had|worked on)\b)",
    re.I,
)
_DENIED_EVENT = re.compile(
    r"^(?:今天|昨天|前天|上周|上个月|去年)?我们?"
    r"(?:今天|昨天|前天|上周|上个月|去年|从来|一直|过去|其实|以前|并|还){0,3}"
    r"(?:没有|没|不曾|从未|未曾)"
    r"(?:去|见|做|吃|喝|参加|旅行|考试|通过|买|获得|结婚|离婚|毕业|获奖|入职|辞职)"
)
_STATUS = re.compile(
    r"(?:我|现在|今天|最近).{0,10}(?:好累|有点累|困了|很忙|生病|发烧|感冒|不舒服|休假|在家|加班|饿了|要休息|睡不着)"
)
# An undated introduction of a named pet is a lasting fact. Never infer the
# pet's identity from a display name or merge different phrasings by name.
_PET = r"(?:一只|只)?(?>小?猫咪?|小?狗狗?|小?兔子?|鹦鹉|仓鼠|龙猫|宠物)"
_PET_FACT = re.compile(
    rf"^(?:我(?:们|家)?(?:(?:和|与|跟)[\w·]{{1,10}}一起|一起)?(?:收养|领养)了{_PET}"
    rf"|我(?:家|养|家养)的?{_PET}(?:名叫|名字是|叫做?|取名为?))"
    r"[\w·-]{1,16}$"
)
_SELF_FACT = re.compile(
    r"^(?:我(?:们|家)?(?:只|还|曾经)?(?:养|有|拥有)(?:的?是|[了过]|[0-9零一二三四五六七八九十两])|"
    r"我(?:们)?(?:负责|设计|开发|编写|制作|创建|维护|运营|研究|搭建|管理)的.{1,32}(?:是|有|叫|用|支持|名为)|"
    r"我(?:的.{1,18}(?:是|在|叫|有)|养了?|有一|拥有|来自|出生在|擅长|精通|会[说弹唱讲画]|经常|每周|每天|总是|从事)|my .{1,24} is |i (?:have|live in|am) )",
    re.I,
)
_PROJECT = re.compile(
    r"(?:项目(?:名)?|应用|软件|插件|工具|系统|程序|产品|网站|服务)(?:是|叫做?|名为|取名为)\s*[《“「\"]?([^》」”\"，,。 \n]{1,30})|"
    r"(?:开发|编写|在做|写了?|负责|启动|发布|做了?|讨论过?)(?:一[个款套]|名为|叫做?|了|的|在){0,3}[\s《“「\"]*"
    r"([^，。；,》」”\"\n]{1,38}?)(?:[》」”\"]?(?:的)?(?:项目|应用|软件|插件|工具|系统|程序|产品|网站|服务|App)|[》」”\"])",
    re.I,
)
_COMPANION = re.compile(
    r"我(?:上个月|上周|本周|今天|明天|昨天|上次)?(?:和|与|跟)([\w·]{1,18}?)(?:一起|(?:昨|今|明)天|去了|参加|约好|讨论|在)"
)
_PLACE = re.compile(
    r"(?:去过|去(?!世)了?|到达|回到|搬到了?|(?<![现正])在)"
    r"(?!开发|做|学|参加|写|上班|讨论|看|吃|喝|见|玩|考|打|准备|研究|用|读)"
    r"([\u4e00-\u9fff]{2,8}?)(?:参加|旅行|旅游|见面|出差|学习|工作|读书|讨论|度假|玩了|的(?:计划|会场|公园|大学|学校|图书馆)|了?$)"
)
_SOFTWARE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_+.#-]{1,31}")
_CLAUSE_PREFIX = re.compile(
    r"^(?:(?:对了|另外|其实|顺便说|还有|但是|不过|但|更正(?:一下)?|纠正(?:一下)?|你说错了|我说错了)[,，:：\s]*){1,2}"
)


def fragments(text: str) -> list[str]:
    """Keep coordinated corrections intact while separating independent claims."""
    result: list[str] = []
    for sentence in _SENTENCE.split(text):
        if (
            _PART.search(sentence)
            and (detail := conversation_detail(sentence.strip()))
            and detail[0] in {"status", "address"}
        ):
            result.append(sentence.strip())
            continue
        parts: list[str] = []
        for part in _PART.split(sentence):
            part = part.strip()
            if not part:
                continue
            also = re.search(r"也(?=喜欢|不喜欢|不[喝吃用]|爱[喝吃用])", part)
            if also and _PREFERENCE.fullmatch(part[: also.start()]):
                parts.append(part[: also.start()])
                part = part[also.start() :]
            parts.append(part)
        for i, part in enumerate(parts):
            if i and (
                (
                    _CORRECTION.match(part)
                    and re.search(
                        r"不|原来|以前|过去|之前|曾经|别叫|从|说错", parts[i - 1]
                    )
                )
                or (
                    re.search(
                        r"项目|影片|设计|软件|工具|应用|系统|产品|网站|程序|宠物|收养|领养|养了|开发|创作",
                        parts[i - 1],
                    )
                    and re.fullmatch(
                        r"(?:名(?:字|称)?|项目名|小名|代号|昵称|取名)(?:是|叫|为).{1,40}",
                        part,
                    )
                )
                or (
                    _PLAN.search(parts[i - 1])
                    and (_CANCELLED.search(part) or _UNFINISHED.search(part))
                )
                or (
                    _EVENT.search(parts[i - 1])
                    and re.match(
                        r"^(?:但|但是|不过)?(?:没考过|没通过|失败了|没成功|未通过|没拿到)",
                        part,
                    )
                )
            ):
                result[-1] += "，" + part
            else:
                result.append(part)
    return result


def _preference(text: str) -> tuple[str, str, int] | None:
    match = (
        _PREFERENCE.fullmatch(text)
        or _INTEREST.fullmatch(text)
        or _EN_PREF.fullmatch(text)
        or _HABIT.fullmatch(text)
    )
    if not match:
        return None
    stance = match["stance"].lower()
    verb = (match.groupdict().get("verb") or "").lower()
    value = re.sub(r"(?:了|啦|哦|呀|的习惯|呢)$", "", match["value"]).strip(
        ' ：:《》“”"'
    )
    value = re.sub(
        r"^的(?:颜色|食物|饮品|饮料|水果|口味|编程语言|语言|工具)?是", "", value
    )
    if not value or len(value) > 64 or value.startswith(("了", "过", "的是不是")):
        return None
    # Some negative modal constructions share a prefix with tool preferences.
    if stance in {"不", "不再"} and (
        verb == "用"
        and re.match(r"[你您再去管]|担心|麻烦|着急|害怕|操心|考虑", value)
        or verb == "看"
        and value == "好"
    ):
        return None
    if not verb and stance in {"不再", "不想再", "不", "改", "换", "只", "经常", "常"}:
        return None
    if verb in ("喝", "drink", "drinking") or _DRINK.search(value):
        category = "drink"
    elif verb in ("吃", "eat", "eating") or _FOOD.search(value):
        category = "food"
    elif verb in ("用", "使用", "use", "using") or _TOOL.search(value):
        category = "tool"
    elif value.endswith("色"):
        category = "color"
    else:
        category = "like"
    negative = stance.startswith(
        ("不", "没", "讨厌", "反感", "hate", "dislike", "no longer", "don", "do not")
    )
    return f"preference.{category}", value, -1 if negative else 1


def _plan(text: str) -> tuple[str, str] | None:
    marker = _PLAN.search(text)
    if _UNFINISHED.search(text):
        if not marker and "完成" not in text:
            return None
        status = (
            "unknown" if re.search(r"待定|未定|没定|不确定|没决定", text) else "pending"
        )
    elif _CANCELLED.search(text):
        if not marker and not re.search(r"取消|放弃|不去了|作废", text):
            return None
        status = "cancelled"
    elif (
        (done := _COMPLETE.search(text))
        and not (
            marker
            and marker.start() < done.start()
            and not re.search(r"已|终于|完成了", text)
        )
        and not _FUTURE.search(text)
        and not re.search(r"(?:要|会|计划|准备|打算|想|预计|争取|得)完成", text)
    ):
        status = "completed"
    elif marker or _FUTURE.search(text):
        status = "pending"
    else:
        return None
    target = re.sub(r"[，,](?:但是|但|不过|却|最后|结果|后来|最终).+$", "", text)
    target = _TIME_WORD.sub("", target)
    target = re.sub(
        r"^(?:我们?|本人|最终|已经|已|终于|还没|尚未|决定|的|没能|要|会|将){1,6}",
        "",
        target,
    )
    target = _CANCELLED.sub("", _COMPLETE.sub("", _UNFINISHED.sub("", target)))
    target = _PLAN.sub("", target).strip("是的了要去，,。 ")
    target = target.removesuffix("的还")
    if not target or len(target) > 100:
        return None
    return status, target


def entities(text: str) -> tuple[tuple[str, str, str], ...]:
    """Extract named mentions without resolving them to platform identities."""
    items: list[tuple[str, str, str]] = []
    if project_name := re.search(
        r"(?:项目|影片|软件|工具|应用|系统|产品|网站|程序|开发|创作).{0,36}?[，,](?:名(?:字|称)?|项目名|代号|取名)(?:是|叫|为)[《“「\"]?([^》」”\"，。,\s]{1,30})",
        text,
    ):
        items.append((project_name[1], "project", "名称"))
    elif project := _PROJECT.search(text):
        items.append(((project[1] or project[2]).strip(), "project", "项目"))
    if feature := re.search(
        r"^我(?:们)?(?:给|为)([\w·.+-]{2,28}?)(?:新增|添加|加了|实现了|开发了|修复了|更新了).{1,45}(?:功能|模块|支持|界面|插件|问题|缺陷)",
        text,
    ):
        items.append((feature[1], "project", "更新"))
    for title in re.findall(r"《([^》\n]{2,32})》", text)[:2]:
        items.append((title, "topic", "作品"))
    if companion := _COMPANION.search(text):
        items.append((companion[1], "person", "同行"))
    if place := _PLACE.search(text):
        items.append((place[1], "place", "地点"))
    for tag in _SOFTWARE.findall(text)[:3]:
        if not tag.islower() and len(tag) >= 2 and not any(i[0] == tag for i in items):
            items.append((tag, "topic", "提及"))
    return tuple(items)


def atom(source: Message, text: str) -> Draft | None:
    """Derive one factual proposal from an admitted clause, preserving its wording."""
    value = _CLAUSE_PREFIX.sub("", text)
    value = re.sub(
        r"^(?:\d{4}[-年/])?\d{1,2}[-月/]\d{1,2}[日号]?[：:\s]*(?=我)", "", value
    )
    if not value or len(value) > 600 or transient_step(value):
        return None
    tail = value.rsplit("，", 1)[-1]
    if change := re.search(
        r"(?:不再?|以前|曾经|过去).{1,36}?(改[喝吃用穿]|换成|现在只)", tail
    ):
        tail = tail[change.start(1) :]
    historical = source.at if _PAST.match(value) else None
    base = Draft(
        text=text,
        kind="fact",
        evidence_ids=(source.id,),
        event_at=event_time(text, source.at, zone=source.zone),
        valid_from=source.at,
    )
    if detail := conversation_detail(value):
        category, alias = detail
        if category in {"emotion", "status"}:
            return replace(
                base,
                kind=category,
                confidence=0.85 if "我" in value else 0.72,
                importance=0.54 if category == "emotion" else 0.3,
            )
        # A mention of a past nickname is evidence of an interaction. It
        # never sets a user's name, changes a persona, or merges accounts.
        return replace(
            base,
            kind="episode",
            subject="interaction",
            attribute="episode.address" if alias else "",
            value=alias,
            confidence=0.7,
            importance=0.56,
            entities=((alias, "topic", "旧称"),) if alias else entities(text),
        )
    for attribute, pattern in _PROFILE_PATTERNS:
        if match := pattern.match(tail):
            name = re.sub(
                r"(?:就好(?:了)?|就行(?:了)?|吧|了)$", "", tail[match.end() :]
            ).strip()
            if not name or len(name) > 50:
                continue
            if attribute in {"name", "address"} and (
                _NOT_A_NAME.search(name)
                or not re.fullmatch(r"[\w·・.'’ -]{1,32}", name)
            ):
                continue
            polarity = -1 if match.groupdict().get("no") else 1
            tags = ()
            if polarity == 1 and attribute in {"name", "address", "city"}:
                category = "place" if attribute == "city" else "person"
                label = {"city": "居住地", "name": "姓名", "address": "称呼"}[attribute]
                tags = ((name, category, label),)
            return replace(
                base,
                kind="profile",
                valid_to=historical,
                attribute=f"profile.{attribute}",
                value=name,
                polarity=polarity,
                importance=0.8,
                confidence=0.94,
                entities=tags,
            )
    for pattern in _RELATION:
        if (match := pattern.fullmatch(value)) and _ROLE.fullmatch(match["role"]):
            person, role = match["person"], match["role"]
            denied = bool(match.groupdict().get("no"))
            return replace(
                base,
                kind="relation",
                valid_to=source.at if match.groupdict().get("past") else historical,
                attribute=f"relation.{person}",
                value=role,
                polarity=-1 if denied else 1,
                importance=0.78,
                confidence=0.92,
                entities=() if denied else ((person, "person", role),),
            )
    if pref := _preference(tail):
        key, item, polarity = pref
        return replace(
            base,
            kind="preference",
            valid_to=historical,
            attribute=key,
            value=item,
            polarity=polarity,
            importance=0.7,
            confidence=0.92,
            entities=((item, "topic", "偏好" if polarity == 1 else "不偏好"),),
        )
    tags = entities(text)
    if _DENIED_EVENT.match(value):
        return replace(base, kind="episode", polarity=-1, importance=0.6, entities=tags)
    if _IMPACT.search(value) and not (
        _PLAN.search(value) or _FUTURE.search(value) or _UNFINISHED.search(value)
    ):
        return replace(base, kind="important", importance=0.88, entities=tags)
    if plan := _plan(value):
        status, target = plan
        return replace(
            base,
            kind="plan",
            attribute="plan",
            value=target,
            plan_status=status,
            importance=0.74,
            event_at=event_time(text, source.at, status == "pending", zone=source.zone),
            entities=tags or ((target, "event", "约定"),),
        )
    if personal_feeling(value):
        return replace(base, kind="emotion", importance=0.55, entities=tags)
    if _STATUS.search(value):
        return replace(base, kind="status", importance=0.3, entities=tags)
    if (
        _PET_FACT.fullmatch(value)
        and base.event_at == source.at
        and not _TIME_WORD.search(text)
    ):
        return replace(base, importance=0.7, entities=tags)
    if _WORK.search(value):
        if any(kind == "project" for _, kind, _ in tags) or re.search(
            r"应用|系统|产品|项目|插件|软件|网站|程序|相册|地图|课程表", value
        ):
            return replace(base, kind="episode", importance=0.65, entities=tags)
        return replace(base, kind="working", importance=0.5, entities=tags)
    if _EVENT.search(value):
        return replace(base, kind="episode", importance=0.62, entities=tags)
    if _SELF_FACT.search(value) or (tags and _PROJECT.search(value)):
        return replace(base, importance=0.62, entities=tags)
    return None


def manual(message: Message) -> Draft:
    """Build a pinned core note for an explicit, authenticated user action.

    Raises:
        ValueError: If the note is empty, sensitive, or comes from another role.
    """
    text = clean(message.text)
    if (requested := explicit_body(text)) is not None:
        text = requested
    if not direct_statement(text) or message.role not in {"user", "manual"}:
        raise ValueError("A direct, non-sensitive statement is required")
    draft = atom(message, text.rstrip("。！!；;.")) or Draft(
        text,
        "core",
        (message.id,),
        event_at=event_time(text, message.at, zone=message.zone),
        valid_from=message.at,
        entities=entities(text),
    )
    return replace(
        draft, text=text, kind="core", pinned=True, confidence=1.0, importance=0.95
    )


def local_extract(messages: list[Message]) -> list[Draft]:
    """Extract local facts in source order, retaining direct evidence references."""
    drafts: list[Draft] = []
    for message in messages:
        if not collectible(message.text, message.role):
            continue
        text = clean(message.text)
        if message.role == "image":
            if len(text) <= 600:
                drafts.append(
                    Draft(
                        f"图片描述：{text}",
                        "episode",
                        (message.id,),
                        subject="image",
                        attribute="image.description",
                        event_at=event_time(
                            text,
                            message.at,
                            bool(re.search(r"日程|预告|将于|安排", text)),
                        ),
                        valid_from=message.at,
                        importance=0.45,
                        confidence=0.6,
                        entities=entities(text),
                    )
                )
        elif (requested := explicit_body(text)) is not None:
            if direct_statement(requested):
                drafts.append(manual(message))
        else:
            for fragment in fragments(statement_text(text))[:16]:
                if draft := atom(message, fragment):
                    drafts.append(draft)
    return drafts
