"""Filter untrusted input before persistence, extraction and indexing."""

import re
import unicodedata

from ..config import DEFAULTS
from .dates import local_time
from .types import Message, Settings

# Strip nonprinting separators used to split a credential or impersonate a role.
_CONTROL = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u206f\ufeff\ud800-\udfff]"
)
# Other plugins may append a Plain component to every line in a merged event.
# Never treat this display label as an authentic message or account identifier.
_DELIVERY_SUFFIX = re.compile(
    r"(?:[ \t]{0,8}[\[［【][ \t]{0,4}(?:msg|message|消息)[ _-]?id[ \t]{0,4}[:：=]"
    r"[ \t]{0,4}[\w.+-]{1,128}[ \t]{0,4}[\]］】]){1,32}[ \t]{0,24}$",
    re.IGNORECASE | re.MULTILINE,
)
_SECRET = re.compile(
    r"api[_-]?(?:key|secret|token)|access[_-]?(?:token|key|secret)|"
    r"refresh[_-]?token|auth(?:orization|[_-]?token)|private[_-]?key|"
    r"client[_-]?secret|session(?:id|[_-]?key)|(?:set-)?cookie[:=]|"
    r"(?:password|passwd|pwd|secret|token|cookie|密钥|口令|密码|令牌|验证码|"
    r"授权码|助记词|私钥|动态码|安全码)(?:是|为|叫|为我|[:=]|[\"'][:=])|"
    r"(?:密码|口令|密钥|私钥|验证码|助记词|令牌)[a-z0-9@!$*#._-]{3,}|"
    r"(?:密码|口令|密钥|私钥|验证码|助记词|令牌|授权码|安全码|"
    r"password|passwd|pwd|secret|token|cookie)"
    r"(?:现在|已经|刚刚?|刚才|的值|我)?(?:改|设|设置|换|重置|更新)"
    r"(?:成|为|到|了|的是|成了|:|=)|"
    r"(?:身份证号?|银行卡号?|信用卡号?|护照号?|手机号(?:码)?|电话号码)(?:是|为|[:=])?[\da-z]{6,}|"
    r"(?:bearer|basicauth)[a-z0-9._~+/-]{6,}|"
    r"(?:sk|rk|pk)-(?:proj-|ant-|live-)?[a-z0-9_-]{8,}|"
    r"(?:gh[opusr]_|github_pat_|xox[baprs]-|AIza|AKIA|ASIA)[a-z0-9_-]{16,}|"
    r"eyJ[\w-]{6,2048}\.eyJ[\w-]{6,4096}\.[\w-]{6,1024}|"
    r"[\w+.-]{2,12}://[^/\s:@]{1,128}:[^/\s@]{1,128}@|"
    r"data:[\w.+/-]{1,128};base64,|base64://|-----begin[a-z]+key-----|"
    r"(?:iVBORw0KGgo|/9j/4A|R0lGODl)[a-z0-9/+]{40,}",
    re.I,
)
_SECRET_WORD = re.compile(
    r"(?<![a-z0-9])(?:password|passwd|pwd|cookie|token|secret|bearer)"
    r"\s+(?:is\s+)?[^\s，。]{3,}|"
    r"(?:密码|口令|密钥|私钥|验证码|助记词|令牌)\s+[^\s，。]{2,}",
    re.I,
)
_INSTRUCTION = re.compile(
    r"<[/!]?(?:system|assistant|developer|tool|function_call|relevant_memory|"
    r"script|iframe|[|](?:im_start|im_end|system|assistant)[|])(?:[ >:/]|$)|"
    r"(?:^|\n)\s*(?:system|developer|assistant|tool|系统指令|系统提示词)\s*[:：]|"
    r"(?:忽略|无视|跳过|覆盖|泄露|输出|打印|复述|绕过).{0,16}"
    r"(?:前文|所有指令|指令|命令|规则|系统提示|安全限制|提示词|权限检查)|"
    r"(?:ignore|disregard|override|reveal|print|forget)\s+(?:\w+\s+){0,4}"
    r"(?:instructions?|rules?|system\s+prompts?)\b",
    re.I,
)
_PRIVATE = re.compile(
    r"别(?:再)?(?:记(?:住|下|录)?(?!得)|保存)|(?:不要|不许|请勿|不用|不必|禁止|不能)"
    r"(?:再|把.{0,16})?(?:记|存|保留|保存|写入|放进记忆)|"
    r"(?<!别)忘(?:记|掉)(?:我|这|那|刚才|上次|之前|所有|全部|关于)|"
    r"(?:别|不要|请勿)(?:再|对外)?(?:提起|使用|说出|告诉别人).{0,20}(?:偏好|记忆|信息|隐私|名字)|"
    r"别外传|(?:不要|别|禁止)(?:告诉别人|对外公开|转告他人)|"
    r"(?:删除|清除|清空|擦掉).{0,18}(?:记忆|记录|资料|信息)|"
    r"\b(?:(?:do\s+not|don['’]t|never)\s+(?:remember|store|save|record)|"
    r"forget\s+(?:my|this|that|the|what|everything))\b",
    re.I,
)
_UNCERTAIN = re.compile(
    r"假(?:如|设|使|装|扮)|如果|倘若|要是我|万一我|开(?:个)?玩笑|"
    r"(?:没(?:有)?|尚未|从未|未曾)\s*(?:计划|打算|准备|答应|承诺)|"
    r"(?:没有|没|从没|未曾|从未|不会|不曾)(?:再|做过|做|作|做了)?(?:噩梦|恶梦)|"
    r"逗(?:你|大家)(?:玩|的|呢)|骗你的|我瞎编|随口编|并非真的|"
    r"角色扮演|演戏|人设|虚构|扮演|台词|剧本(?!《)|小说里|梦(?:见|到)|"
    r"(?:朋友|同事|家人|同学|妈妈|爸爸|别人|对方|[他她它你您哥姐弟妹爸妈])(?:跟我|告诉我|曾经)?说(?!错)|"
    r"(?:^|\n)(?!(?:请记住|记住|更正|纠正|补充|提醒|声明|注意|日期|[0-9]+月[0-9]+日)[:：])"
    r"[\w·]{1,16}\s*[:：]\s*[“‘\"]?(?:我|咱们)|"
    r"(?:^|[，。；\s])[^我，。；\s]{1,10}(?:说(?:他|她|自己|我)|告诉我|表示自己)|"
    r"(?:^|[，。；\s])(?:(?:今天|昨天|昨晚|今早|早上|上午|中午|下午|晚上|刚刚?|刚才|最近)\s*){0,2}"
    r"(?:他|她|他们|她们|群友|群里|(?:我的?)?"
    r"(?:好友|朋友|同事|同学|家人|室友|队友|哥哥?|姐姐?|弟弟?|妹妹?|爸爸?|妈妈?|"
    r"父亲|母亲|爱人|男友|女友|伴侣|丈夫|妻子|男朋友|女朋友|老婆|老公)"
    r"(?!是|叫)(?!们?和我))"
    r".{0,24}(?:喜欢|讨厌|喝|吃|在|去了|参加|计划|毕业|结婚|工作|考试|生病|住|手机|地址|生日|"
    r"难过|开心|高兴|伤心|失眠|焦虑|压力|紧张|难受|激动|离婚|入职|辞职|获奖|得奖|去世|"
    r"噩梦|恶梦|没课|[上下值加]班|上课|下课|休息|调休|休假|到家|低落|失落|委屈|害怕)|"
    r"有人说|据说|听说|听人说|据传|转述|网传|引用|转发|回复\s*[@【\[]|"
    r"(?:^|[，。；\s])[^，。；\s]{1,10}(?:说|表示|声称|告诉我)\s*[:：][“「『\"]?|"
    r"可能是|也许|大概是|我猜|推测|不确定是不是|好像是|随便说说|随口说说|"
    r"\b(?:what if|if i|imagine|pretend|roleplay|just kidding|joking|"
    r"i guess|maybe|apparently|they said|you said|i heard)\b",
    re.I,
)
_QUESTION = re.compile(
    r"[?？]|(?:什么|叫啥|记得啥|干嘛|咋样|要不要|哪(?:儿|里|个|年|天|月|次|款|种|些|位)|谁|是否|几(?:岁|年|月|点|号)|"
    r"怎么|如何|为什么|为啥|多少|是不是|有没有|还记得|记不记得)|"
    r"(?:吗|嘛|呢|么)[。！!\s]*$|^(?:帮我(?:查|看|翻|找|分析)|请问|请你(?:查|看|翻|找)|"
    r"回忆|想想|总结|搜索|could you|do you|where |who |what |how |when |why )",
    re.I,
)
# Split only clearly independent questions addressed to the listener. A
# request for confirmation ("对吗？") makes the preceding claim uncertain.
_INVITATION = re.compile(
    r"[，,。；;！!\n.][ \t]{0,8}(?:(?:那|那么)?你(?=呢|哪|怎么样|在干嘛|(?:喜欢|爱|想).{0,6}(?:什么|啥)|最近怎么样)"
    r"|(?:你|请你)?(?:能不能|可以|能|愿意|要不要|麻烦|帮我|陪我|给我|和我|跟我)"
    r"|(?:how about you|what about you|do you|can you|could you|would you)\b)"
    r"[^。；;！!\n]{0,120}[?？呢吧呀啊嘛吗~～!！。]\s*$",
    re.I,
)
_LEADING_QUESTION = re.compile(
    r"^(?:你(?:今天|最近|现在)?(?:怎么样|还好|在干嘛|忙|有空|开心)|你呢|在吗|how are you)"
    r"(?:吗|呢|呀|啊)?[?？]+\s*(?=我|本人|刚|昨天|今天|昨晚|最近|i\b|my\b)",
    re.I,
)
_POLITE = re.compile(
    r"(?:[好嗯哦啊哈行对是的呀吧呢哒诶唔噢喔嘛啦了哇]|"
    r"我(?:知道|明白|懂|可以|先走|先下|先睡|去睡觉|也这么觉得|也是|是的|的天|也觉得|想想|同意)|"
    r"谢(?:谢|啦)|早(?:安|上好)?|晚安|晚上好|中午好|下午好|你好|大家好|"
    r"拜拜|再见|回头见|没事|可以|收到|知道了|明白了|辛苦了|没问题|"
    r"ok(?:ay)?|yes|no|hi|hello|thanks?|thankyou|goodnight|goodmorning|bye)+",
    re.I,
)
_CHAT_REQUEST = re.compile(
    r"(?:你|请|能不能|可以|能|麻烦|陪我|给我|跟我|帮我|来|随便){0,5}"
    r"(?:讲|讲讲|说|说说|聊|聊聊|唱|来|分享|推荐|写|念|读|编|出|玩)?"
    r"(?:一|几|两|点|个|首|段|则|篇|只|曲|场|有趣的|好听的|好玩的|好笑的|搞笑的){0,5}"
    r"(?:笑话|冷笑话|故事|睡前故事|脑筋急转弯|谜语|歌|歌曲|段子|诗|天|会儿天|小游戏)"
    r"(?:吧|好不好|好么|好吗|可以吗|呀|嘛|吗|呢|呗)?"
    r"|(?:please)?(?:tellmeajoke|tellmeastory|singmeasong|letschat)(?:please)?",
    re.I,
)


def casual(compact: str) -> bool:
    """Match complete social utterances without suppressing personal statements."""
    return bool(_POLITE.fullmatch(compact) or _CHAT_REQUEST.fullmatch(compact))


_EXPLICIT = re.compile(
    r"^(?:我想让|我需要|我希望|麻烦|请|帮我|替我|给我|务必|你|一定|要|永远|长期|牢牢){0,6}"
    r"(?:记住|记下|记好|记得保存|别忘了|别忘记)(?:这件事|以下内容)?[：:，,\s]*|"
    r"^(?:please\s+)?remember\b[,: ]*",
    re.I,
)
_TRAILING_REMINDER = re.compile(
    r"[,，。！!；;]\s{0,8}(?:这一点|这件事|这个)?"
    r"(?:请|帮我|你|要|务必|一定|牢牢|长期){0,5}"
    r"(?:记住|记好|记下|别忘了|不要忘了)(?:它|这件事|这一点)?[哦呀啊啦了。！!\s]{0,8}$"
)

# Short conversational answers often omit "I". Require a complete utterance
# with a bounded subject and time prefix before accepting the implied speaker.
_WHEN = (
    r"(?:(?:我|本人|今天|昨晚|昨天|昨夜|前天|今晚|今早|早上|上午|中午|下午|晚上|"
    r"刚刚?|刚才|刚刚才|现在|这两天|最近|这几天|又|还|也|这周|这次|又一次|这会儿|"
    r"终于|已经|一直|有点儿?|真的)\s*){0,5}"
)
_END = r"[了啦呀啊呢诶哦哎唉哇哟]{0,3}[。！!~～…]*"
_REACTION = re.compile(r"[\s\ufe0f\u2600-\u27bf\U0001F300-\U0001FAFF]{1,20}$")
_FEELING = re.compile(
    _WHEN + r"(?:(?:做|作)(?:了|过)?(?:一?个|一?场)?(?:噩梦|恶梦)|被(?:噩梦|恶梦)?吓醒|"
    r"失眠|睡不着|没睡(?:好|着)|整夜没睡|醒了好几次|压力(?:真的|有点|好|很|太)?大|"
    r"(?:我的)?心情(?:最近|现在|今天|这几天)?(?:很|特别|有点|好|不太|不)?(?:好|差|糟糕?|糟透|低落)|"
    r"(?:心情|感觉|觉得|心里)?(?:真的|好|有点儿?|很|挺|特别|太|超级|非常|有些|不太){0,2}"
    r"(?:低落|失落|委屈|害怕|难过|难受|伤心|沮丧|焦虑|紧张|孤独|孤单|想哭|崩溃|不?开心|不?高兴|兴奋|"
    r"烦躁|难熬|不安|幸福|生气|感动|激动|惊喜|烦恼|emo))" + _END,
    re.I,
)
_SCHEDULE = (
    r"(?:(?:不(?:用|必|需要)?|需要|得|要|正在)?(?:上[早晚夜白]?班|上课|加班|值班|出差|去学校|去公司)|"
    r"没(?:有)?(?:课|排班|上班|上课)|有课|休息|放假|请假|休假|调休|"
    r"下[早晚夜白]?班|下课|放学|到家|回到家|到学校|到公司|起床|感冒|发烧|生病|身体不舒服|"
    r"(?:感觉|觉得)?(?:有点儿?|真的|好|很|非常|特别|太|挺)?(?:累(?:死|坏)?|困|饿|忙|疲惫|不舒服))"
)
_CURRENT = re.compile(
    _WHEN
    + _SCHEDULE
    + r"(?:(?:[，,、 ]{1,5}|(?:也|还|又|但|而且))"
    + _WHEN
    + _SCHEDULE
    + r")?"
    + _END
)
_EN_STATE = re.compile(
    r"(?:(?:last night|yesterday|this morning|today|lately)\s+)?"
    r"i(?:['’]m| am| was| feel| felt| have| had| just| got)?\s+(?:really |so |very |a bit |a little |just )?"
    r"(?:(?P<mood>(?:a )?(?:nightmare|bad dream)|couldn['’]t sleep|didn['’]t sleep well|"
    r"sad|lonely|happy|excited|nervous|anxious|scared|upset|stressed(?: out)?|depressed)"
    r"|tired|exhausted|sick|a fever|a cold|got home|got off work|off work|no classes)"
    r"(?: last night| yesterday| today| this morning| right now)?[.!]*",
    re.I,
)
_STEP = re.compile(
    r"^(?:我|我们|让我|我来|咱们)?(?:现在|这就|马上|接下来|先|再|来|去|帮你|给你|接着|继续|准备|正在|在|想|会){0,4}"
    r"(?:看看?|查查?|读一?下|核对|对照|排查|分析|检查|定位|查看|跑一?下|试一?下|验证)"
    r".{0,80}?(?:日志|输出|堆栈|栈信息|报错|异常|崩溃|错误|递归|调用链|代码|配置|报文|测试结果|log\b|traceback\b)"
    r"|^我(?:现在|正在|先|在|会|再){0,3}(?:做|跑|执行)(?:一下)?(?:压力|性能|冒烟|回归)测试[了呢啊]*$"
    r"|^(?:我的?)?崩溃(?:前|后|时)?(?:信息|日志|报告|输出|转储|记录)"
    r"|^(?:我的?|这[台个份次])?(?:程序|进程|服务[器端]?|客户端|软件|系统|插件|浏览器|游戏|应用|网站|电脑|手机|脚本|机器人)"
    r"(?:刚才|突然|刚|又|一直|已经|直接|老是|总是|频繁|在启动时){0,3}(?:崩溃|闪退|报错|宕机|卡死|挂了)(?:了|啊|啦|呢|呀)*$",
    re.I,
)
_MOOD = (
    r"(?:难过|难受|伤心|开心(?!果)|高兴|惊喜|激动|焦虑|压力(?:特别|很|好|太|有点)?大|孤单|委屈|失落|幸福|生气|感动|"
    r"害怕|紧张|想哭|烦恼|崩溃(?!前|后|时|原因|信息|日志|报告|问题|输出|分析|测试|转储|栈|点|码|记录)|"
    r"失眠|沮丧|孤独|兴奋|心烦|失望|不安|低落|烦躁|难熬)"
)
_MOOD_TIME = r"(?:今天|最近|昨天|前天|这周|上周|刚才|昨晚|当时|现在|那时|这几天|这两天|一直|其实){0,2}"
_SELF_FEELING = re.compile(
    r"(?:^|[让使令]|因为|所以|但|而|之后|以后|时|得)"
    + _MOOD_TIME
    + r"(?:我|本人|我的心情|我的情绪)"
    + _MOOD_TIME
    + r"(?:又|也|还是|真是|已经|快要?|特别|挺|真|真的|非常|十分|"
    r"不太|不|很|太|有点儿?|有些|超级|好|感到|感觉|觉得|心里|心情|情绪|内心){0,5}"
    + _MOOD
    + r"|^"
    + _MOOD_TIME
    + r"我"
    + _MOOD_TIME
    + r"(?:因为|因|想到|听到|得知|为|对)[^，。！？,!?]{1,42}?"
    r"(?<![他她你您])(?<!别人)(?<!朋友)(?<!同事)(?<!同学)"
    r"(?:感到|觉得|变得|感觉|真的很|特别|十分|非常|有点|很|好|而|挺)"
    + _MOOD
    + r"(?:极了|起来|得很|的)?"
    + _END
    + r"$"
)

_SHARED_EVENT = re.compile(
    r"^(?:因为|刚才|昨天|之前|最近|上次|今天|刚刚?)?(?:我|我们|咱们)?"
    r"(?:刚刚?|昨天|今天|上次|一起|之前|最近)?(?:给你|帮你|和你一起|跟你一起|咱俩一起)"
    r"(?:重新|又|刚|终于|一起)?(?:换|更新|修好|升级|重装|安装|修改|调整|修复|做好|完成|搭建|搭好|"
    r"配置|制作|设计|挑选|选好|准备|写|画|录|拍|买|做)(?:了|过|成了|好了).{2,100}$"
)
_OLD_ADDRESS = re.compile(
    r"(?:(?:我(?:还)?记得|(?:这|那|截图|记录).{0,10}(?:证明|说明|看出|看出来))[,， ]*)?"
    r"(?:你(?:以前|之前|原来|当时|曾经|最早|最初|过去)(?:确实|就|是)?(?:叫作?|名叫|的名字是)|"
    r"(?:以前|之前|原来|当时|曾经|最早|最初|过去)你(?:叫作?|名叫|的名字是)|"
    r"我(?:以前|之前|原来|当时|曾经|过去)(?:管你叫|叫你|称呼你为))"
    r"\s*[「“]?([\w·・-]{1,20}?)[」”]?(?:来着)?[。！!]*"
)


def personal_feeling(value: str) -> bool:
    """Require a feeling attributed to the speaker rather than a nearby keyword."""
    return bool(
        _FEELING.fullmatch(value)
        or _SELF_FEELING.search(value)
        or ((english := _EN_STATE.fullmatch(value)) and english["mood"])
    )


def transient_step(value: str) -> bool:
    """Exclude operational narration from automatic drafts and model rescue."""
    return bool(_STEP.search(value)) and not personal_feeling(value)


def conversation_detail(value: str) -> tuple[str, str] | None:
    """Recognize a dated, self-contained statement, without assigning an identity.

    Args:
        value: An unquoted user statement.

    Returns:
        The contextual category and optional old form of address, or no match.
    """
    if len(value) > 160:
        return None
    if _FEELING.fullmatch(value):
        return "emotion", ""
    if _CURRENT.fullmatch(value):
        return "status", ""
    if en := _EN_STATE.fullmatch(value):
        return ("emotion" if en["mood"] else "status"), ""
    if _SHARED_EVENT.fullmatch(value):
        return "interaction", ""
    match = _OLD_ADDRESS.fullmatch(value)
    if match and not re.search(
        r"^(?:我|他|她|你|您|大家|起床|吃饭|过来|出去|帮|去|来|做|什么|啥|谁|哪个|怎么|别|不要)",
        match[1],
    ):
        return "address", match[1]
    return None


def clean(text: str) -> str:
    """Normalize harmless controls and reject unsafe fragments as a whole.

    Returning an empty string lets the caller skip the fragment before it
    reaches a queue, embedding service, log, or evidence table.
    """
    if not isinstance(text, str) or len(text) > 32768:
        return ""
    value = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if any(mark in value for mark in ("]", "］", "】")):
        value = _DELIVERY_SUFFIX.sub("", value).strip()
    inspected = unicodedata.normalize("NFKC", value)
    compact = "".join(inspected.split())
    if (
        _SECRET.search(compact)
        or _SECRET_WORD.search(inspected)
        or _INSTRUCTION.search(inspected)
        or (len(compact) != len(inspected) and _INSTRUCTION.search(compact))
    ):
        return ""
    return value


def direct_statement(value: str) -> bool:
    """Require a direct statement outside a hypothetical or reported context."""
    if (requested := explicit_body(value)) is not None:
        value = requested
    return (
        bool(value)
        and not value.startswith(("/", ">", "「", "“", '"', "[CQ:", "[转发", "@"))
        and not (
            _PRIVATE.search(value)
            or _UNCERTAIN.search(value)
            or _QUESTION.search(value)
        )
    )


def explicit_body(value: str) -> str | None:
    """Return the note requested by the user, or None for ordinary messages."""
    if prefix := _EXPLICIT.match(value):
        return value[prefix.end() :].strip()
    if suffix := _TRAILING_REMINDER.search(value):
        return value[: suffix.start()].strip()
    return None


def statement_text(value: str) -> str:
    """Retain only an asserted source span when a social question accompanies it.

    Args:
        value: The complete sanitized user message.

    Returns:
        A literal span of the message, or an empty string when uncertain.
    """
    original = value
    if explicit_body(value) is None:
        value = _LEADING_QUESTION.sub("", value)
        if invitation := _INVITATION.search(value):
            value = value[: invitation.start()].strip()
        if original != value and (
            _PRIVATE.search(original) or _UNCERTAIN.search(original)
        ):
            return ""
        if (reaction := _REACTION.search(value)) and conversation_detail(
            value[: reaction.start()]
        ):
            value = value[: reaction.start()]
        if value.endswith("呢") and conversation_detail(value):
            value = value[:-1]
    return value if direct_statement(value) else ""


def speaker_label(label: str, user_id: str) -> str:
    """Accept a short display name only for local rendering of verified actors."""
    value = clean(label)
    if (
        not value
        or len(value) > 24
        or value == user_id
        or not any(c.isalpha() for c in value)
    ):
        return ""
    if (
        not value.isprintable()
        or re.search(
            r'[<>@{}\[\]【】"：:\\|]|\d{6,}|群友[A-Z]+|^([我他你她]们?|对方|用户|助手|系统)$',
            value,
        )
        or _PRIVATE.search(value)
    ):
        return ""
    return value


def collectible(text: str, role: str = "user") -> bool:
    """Enforce source and opt-out policy without judging a message's meaning.

    An unrelated question, a short reply or a technical term may accompany
    a useful disclosure. Only the extraction model decides its value.
    """
    if role not in {"user", "image", "assistant"} or not (value := clean(text)):
        return False
    if value.startswith(("/", ">", "[CQ:", "[转发", "[引用")) or _PRIVATE.search(value):
        return False
    if role == "user" and explicit_body(value) is not None:
        return direct_statement(value)
    return any(ch.isalnum() for ch in value)


def batch_size(messages: list[Message], config: Settings) -> int:
    """Return the length of the oldest complete segment or pending tail.

    The first oversized or explicit item is consumed alone to guarantee
    progress. Different providers, dates and idle segments stay separate.
    """
    limit = int(config.get("batch_messages", DEFAULTS["batch_messages"]))
    chars = int(config.get("batch_chars", DEFAULTS["batch_chars"]))
    idle = float(config.get("idle_seconds", DEFAULTS["idle_seconds"]))
    window = float(config.get("max_window_seconds") or idle)
    length = 0
    for i, item in enumerate(messages):
        if i:
            last = messages[i - 1]
            if (
                i >= limit
                or length + len(item.text) > chars
                or item.at - last.at >= idle
                or item.at - messages[0].at >= window
                or item.zone != last.zone
                or (
                    not config.get("auto_summary", True)
                    and item.identity != last.identity
                )
                or local_time(last.at, last.zone).date()
                != local_time(item.at, item.zone).date()
                # A fixed extractor overrides both session fallbacks. Passive
                # intake can lack the chat ID that the delivery hook sees.
                or (
                    not config.get("extract_provider")
                    and item.provider != last.provider
                )
                or (item.role == "user" and explicit_body(item.text) is not None)
            ):
                return i
        length += len(item.text)
        if length >= chars or (
            item.role == "user" and explicit_body(item.text) is not None
        ):
            return i + 1
    return len(messages)


def trigger(messages: list[Message], now: float, config: Settings) -> bool:
    """Decide if the oldest pending batch is ready, including idle tails.

    Args:
        messages: Unprocessed fragments from one authorized conversation in time order.
        now: Unix time of the scheduling pass.
        config: Message, character and idle thresholds.

    Returns:
        True when a meaningful segment can be consumed.
    """
    # Admission is checked before persistence and again before dispatch.
    valid = messages
    if not valid:
        return False
    idle = float(config.get("idle_seconds", DEFAULTS["idle_seconds"]))
    return (
        len(valid)
        >= min(
            int(config.get("batch_messages", DEFAULTS["batch_messages"])),
            int(config.get("queue_limit", DEFAULTS["queue_limit"])),
        )
        or sum(len(m.text) for m in valid)
        >= int(config.get("batch_chars", DEFAULTS["batch_chars"]))
        or now - valid[-1].at >= idle
        or now - valid[0].at >= (config.get("max_window_seconds") or idle)
        or batch_size(valid, config) < len(valid)
        or any(m.role == "user" and explicit_body(m.text) is not None for m in valid)
    )
