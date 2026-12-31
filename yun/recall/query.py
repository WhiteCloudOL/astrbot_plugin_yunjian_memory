"""Chinese-first, offline intent and calendar analysis."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..access import Access, participant_sql
from ..topics import probes
from ..write import clean, event_time
from ..write.dates import DAY_PATTERN, calendar_zone
from ..write.lifecycle import retained_sql
from ..write.quality import casual
from ..write.types import Settings
from .text import normalize, terms

_SMALL = frozenset(
    """好 好的 好吧 行 可以 明白 明白了 了解 知道了 懂了 辛苦了 没事 没问题
    收到 谢谢 谢谢你 感谢 多谢 谢啦 谢谢啦 嗯好的 好的谢谢 好的晚安 不客气 早安 午安 晚安 早 早上好 中午好
    下午好 晚上好 在吗 你好 您好 大家好 哈喽 嗨 拜拜 再见 回头见 hi hello hey
    thanks thankyou goodnight goodmorning okay ok bye yes no 赞 666""".split()
)
_ACK = re.compile(
    r"(?:(?:好[吧的啦]?|收到|明白了?|知道了?|谢谢你?|多谢|辛苦了|没问题|"
    r"早上好|晚安|再见|拜拜|下次见|回头见|下次聊|[嗯哦啊哈呀哇喔嘿啦哒噢呃唔诶])+)"
)
_FOLLOW = re.compile(
    r"(?:那|那(?:么|个|件事)|上次(?:那(?:个|件事))?|然后|还有|接着|后来|"
    r"那之后|之后|接下来|再然后|再后来|上面那个|这件事|它|他|她)(?:呢|吗|怎么样|如何)?"
    r"|(?:继续|接着说|说下去|说详细点|再详细点|andthen|whataboutthat)"
)
_RECAP = re.compile(
    r"(?:还记得|你还记得)?(?:我们|咱们|我俩|我|你)?(?:上次|上回|之前|前一次|最近一次|最近|刚才)"
    r"(?:我们|咱们|我俩|我|你)?(?:都|一起)?(?:聊|谈|说|讲|讨论)(?:过|了|的|到|些){0,3}"
    r"(?:什么|啥|哪些)(?:事|话题|内容)?(?:来着|吗|呢|呀|啊)?"
)
_OPEN_RECAP = re.compile(
    r"(?:请问|你知道|知道|你还记得|还记得|记得|帮我查查|看看)?"
    r"(?:我(?:自己)?|我们|大家|咱们|上次|最近|刚才|之前|都|又|曾经|在|群(?:聊)?(?:里|内|中)){0,7}"
    r"(?:说|聊|发|讲|提|讨论|发生|做|干)(?:过|了|些|的|点){0,4}"
    r"(?:什么|啥|哪些)(?:话题|事|消息|内容)?(?:来着|吗|嘛|呢|呀|啊){0,3}"
)
_REPLY = re.compile(
    r"(?:你(?:自己)?(?:上次|上回|之前|以前|刚才|当时|曾经|最近|那天|又|是|怎么|都|还|跟我|对我|给我){0,4}"
    r"(?:说过|说了|说的|说啥|说什么|回答|回复|回我|答应|承诺|告诉过|建议过|讲过|讲了)"
    r"|(?:whatdidyou(?:say|reply|promise)|youtoldme))"
)
_SHORT = re.compile(
    r"(?:还记得|记得|知道)?(?:上次|那次|后来|那|这个|那个|他|她|它|这件事|那件事|之后){0,3}"
    r"(?:的|是)?(?:叫(?:什么|啥)(?:名字)?|名字|结果|后来|结局|细节|进度|"
    r"什么(?:颜色|材质|款式|品牌|价格|型号|尺寸|形状|口味|风格|类型|版本|季节|天气)|谁(?:跟|和|陪)我(?:一起)?的?|在(?:哪|哪里|哪儿)|什么时候|哪(?:天|一件|一年|个)|怎么样|如何)"
    r"(?:了|吗|来着|呢|啊)?"
)
# Limit the extra context to questions whose subject has been elided.
# Matching a question word alone would turn "怎么煮面" into a follow-up.
_ELLIPSIS = re.compile(
    r"(?:那|那个|这个|这件事|它|当时|现在|再|后来|最后|最终|之后|然后|到底){0,3}"
    r"(?:(?:是|要|该|会)?(?:怎么|如何|咋|为什么|什么时候|用什么|在哪儿?|哪里|几时)"
    r"(?:回事|解决|处理|办|弄好?|搞定|修好?|做|操作|决定|选|说|安排|改|确定|装|能好)?"
    r"|(?:改|换|调|挪|推迟|提前|定|安排)(?:到|成|在)(?:几点|几时|周几|哪天|什么时候|哪里|哪儿)"
    r"|(?:原因|结果|进度|进展|办法|时间|地点|结论|效果|结局|价格|后续|情况)(?:是什么|如何|怎么样)?"
    r"|是什么(?:原因|情况|结果|办法)|怎么样"
    r"|(?:已经|还|钱|款)?(?:退|交|还|付|交付|入账|修好|发出|通过|搞定|办好|寄到|到手|到账|结清|结算))"
    r"(?:了|的|没|没有|么|吗|呢|呀|啊){0,3}"
)
_TOPIC_SWITCH = re.compile(
    r"换个|另外|还有个|说起|说到|问个|题外|别的|转到|顺便|改聊|@|https?://|[<>]"
)
_QUESTION_WORD = re.compile(
    r"谁|哪位|哪一|哪个|什么|哪里|多少|几时|如何|怎么|为何|哪天"
)
_UNITS = "位个名种件家张条次岁本套只箱支辆台所间亩米升斤克公里年月日点分秒小时人份场万千百颗顿盏队包款组双架顶幅瓶对吨元天针剂页轮趟杯块样枝把笔节副门"
_COUNT = re.compile(
    rf"多少(?!钱|次|天前|年前)|(?<![这那前近头最])几[{_UNITS}](?<!过几[年月日天时分秒])"
)
_COUNT_VALUE = (
    rf"\d|[零〇一二两三四五六七八九十百千万半几多]+[余来多]?[{_UNITS}]"
    r"|(?:数量|总数|共计|合计)[为是有约了共：: ]{0,4}[零〇一二两三四五六七八九十百千万]+"
    r"|没有|为零|不清楚|不知道|尚未|未定|暂无|未统计"
)
_PEOPLE = r"(?:成员|队员|同学|员工|参与者|参加者|用户|嘉宾|观众|选手)"
_HEADCOUNT = re.compile(
    rf"人数.{{0,5}}(?:多少|几)|(?:多少|几)个?(?:人(?!民币)|位|名(?!次)|{_PEOPLE})"
)
_PEOPLE_VALUE = (
    r"(?:\d+|[零〇一二两三四五六七八九十百千万半几多]+)[余来多]?(?:万|千|百)?\s*"
    rf"(?:个?人(?!民币)|名(?!次)|位|个?{_PEOPLE})"
    r"|(?:人数|规模|共计|合计|总数)[为是有约了共：: ]{0,4}[\d零〇一二两三四五六七八九十百千万]+"
    r"|无人|没人|没有人|全员|独自|不清楚|不知道|尚未|未定|未统计"
)
_HABITUAL = re.compile(
    r"课(?:程)?表|排班|时刻表|作息|日程表|每个?|平常|平时|常常|通常|定期|截图|图里"
)
_THIRD = re.compile(
    r"(?:朋友|同事|同学|女友|男友|亲戚|爸爸|妈妈|哥哥|姐姐|弟弟|妹妹|对象|"
    r"老师|导师|同桌|搭档|他|她|它|猫|狗)的?(?:姓名|名字|生日|住处|职业|喜好|口味)"
    r"|(?:他|她|它)(?:喜欢|爱吃|常用|爱喝)"
)
_QUESTION_LEAD = re.compile(
    r"^(?:请问|请你|你还记得|还记得|我记得|记得|你知道吗?|我想(?:知道|了解|问问?|听听|看看)|"
    r"(?:能不能|能|可以|请)?(?:告诉我|帮我|给我|替我)|(?:查查?|说说|问|看看|回忆)(?:一下)?|"
    r"(?:其他|别的|别|另一个|上个|这个)?群(?:聊)?里(?:的)?|以前提到的|上次提到的|关于|[,，\s]){1,6}"
)
_NAMED_SUBJECT = re.compile(
    r"^([\u3400-\u9fffa-z][\u3400-\u9fffa-z0-9·_-]{0,15}?)"
    r"(?=的[\u3400-\u9fffa-z0-9-]{1,10}?(?:是|用的|用)?(?:什么|哪个|啥)(?:品牌|牌子|型号|颜色|版本)"
    r"|(?:的|平时|一般|通常|以前|现在|还|有|最|能|会|不|常|爱|有什么|有哪些){0,3}"
    r"(?:喜欢|偏好|讨厌|吃|喝|忌口|口味|住在|生日|家乡|职业|爱好|习惯|常用))"
)
_HINT = re.compile(
    r"记得|记不记得|回忆|想得起|想起来|翻(?:一翻|一下)?(?:记录|历史)|"
    r"说过|提过|提到|聊过|讲过|介绍过|告诉过|记忆|当时|那次|remember|recall|remind me"
)
_PAST = re.compile(
    r"过去|以前|之前|原来|当初|当年|最初|曾经|上次|上回|先前|此前|那时|"
    r"那天|当时|那次|最早|起初|历史|从前|原先|曾用|多年前|第一次|"
    r"formerly|previous|used to|last time"
)
_NOW = re.compile(
    r"现在|最新|目前|如今|当前|现阶段|最近|至今|依旧|仍然|最后|最终|"
    r"纠正(?:以后|后)|更新(?:以后|后)|才对|正确的|"
    r"还有效|还算数|还能|还在|还适合|仍有效|是否有效|失效了|currently|now\b"
)
_COMPARE = re.compile(
    r"比较|对照|对比|区别|变化|变过|变成|怎么改|改成什么|"
    r"(?:以前|过去|原来|之前|最初).{0,16}[,，。].{0,5}(?:现在|最近|如今)|"
    r"(?:以前|过去|原来|之前|最初).{0,16}(?:和|与|到|跟|后来|再).{0,6}(?:现在|目前|后来|如今)"
    r"|(?:现在|目前|如今).{0,10}(?:和|与|跟)(?:以前|过去|之前)|compare|changed"
)
_MULTI = re.compile(
    r"分别|一共|总共|之间|先后|按时间|一系列|梳理|综合|汇总|总结|哪些|哪几|"
    r"(?:有人|有的|一边).{1,40}[，,、](?:还|也|另)?(?:有人|有的|一边)|"
    r"(?:什么|叫什么|哪里|谁|哪天)[，,？?].{0,10}(?:之后|后来|还|然后|又|同时)|"
    r"几次|都有哪些|共同|关联|之[前后]又|然后又|几件|how many|timeline|"
    r"(?:名称|名字|语言|地址|生日|口味|颜色|类型|地点|时间|角色|方式)(?:和|以及|还有|并且|跟).{2,12}"
)
_RAW = re.compile(
    r"原话|原文|怎么说|具体说|逐字|证据|引用|当时说|截图|照片|图片|图里|摘要|"
    r"原始|聊天记录|verbatim|evidence|exact words"
)
_DETAIL = re.compile(r"详细|仔细|深入|完整|深度|逐条|从头|detail|in depth")
_PERSONAL = re.compile(
    r"我|咱|我们|自己|ta|图里|说过|聊过|上次|\b(?:me|my|mine|our|we)\b"
)
_PLAN = re.compile(
    r"约定|约好|承诺|答应|计划|未完成|没完成|待办|待做|要做|打算|准备去|"
    r"取消|兑现|提醒我|任务|安排|进度|进展|没做完|还没|履行|promise|plan\b|todo"
)
_PREF = re.compile(
    r"喜欢|偏爱|偏好|爱(?:喝|吃|用|看|听)|最爱|讨厌|口味|忌口|习惯|常用|常喝|"
    r"常吃|喝什么|吃什么|还喝|还吃|兴趣|迷上|中意|着迷|爱好|爱烤|喝哪|吃哪|"
    r"prefer|favorite|favourite|do i like"
)
_PERSON_TIME = r"(?:现在|目前|如今|当前|原来|以前|之前|当时|曾经|当初)?"
_PERSON = re.compile(
    rf"我{_PERSON_TIME}(?:叫|的名|的生|的住|居?住|是谁|来自|几岁|的昵称|的别名)|怎么称呼我|"
    r"叫我|称呼|生日|我的家乡|姓名|真名|本名|定居|常住地|住址|住处|"
    r"住的城市|居住地|家在哪|我的职业|我的工作(?!室|站|日)|做什么工作|改回.{0,6}名字|my name|my birthday"
)
_OLD_USER_ADDRESS = re.compile(
    r"(?:以前|之前|原来|当时|曾经|最早|最初|过去)(?:你)?(?:都|是|怎么|管我)?(?:叫我|称呼我|喊我|管我叫|叫我的|喊我的)"
    r"|我(?:以前|之前|原来|当时|曾经|最早|最初|过去)(?:的)?(?:称呼|旧称|昵称)"
)
_OLD_ADDRESS = re.compile(
    r"你(?:以前|之前|原来|当时|曾经|最早|最初|过去)(?:的)?(?:叫(?:啥|什么)|名字|昵称|旧称)|"
    r"(?:以前|之前|原来|当时|曾经|最早|最初|过去)(?:你(?:叫(?:什么|啥)|的名字)|"
    r"(?:我)?(?:怎么称呼你|管你叫|叫你什么))"
)
_BOT_IDENTITY = re.compile(
    r"(?:请问|告诉我|还记得|记不记得)?你(?:还记得|记不记得|还知道|知道|能告诉我|可以告诉我)?"
    r"你?(?:自己|现在|目前|如今|新的){0,2}(?:叫(?:什么|啥)(?:名字)?|"
    r"(?:的)?(?:名字|姓名|昵称)(?:是(?:什么|啥))?|是谁)(?:来着|吗|呢|呀|啊)?"
)
_BOT_PROFILE = re.compile(
    r"(?:那|那么|请问|告诉我|我想知道|我想问问)?(?:你|您)"
    r"(?:本人|自己|的|平时|平常|通常|最近|这两天|现在|比较|更|最){0,4}"
    r"(?:(?:喜欢|偏好|爱喝|爱吃|爱好|口味|职业|生日|家乡|住在|常用|习惯|兴趣)"
    r"[^我咱]{0,22}(?:什么|几[月号]|哪[种天里个款儿些]|啥|吗|呢)"
    r"(?:几号|颜色|口味|饮料|茶|音乐|电影|食物|运动|动物|书|游戏|工作|季节|风格)?"
    r"|(?:有|养成|添|多|改变)(?:了|些|什么|哪些|啥|一个|新的?|小){1,5}(?:习惯|爱好|兴趣|偏好))"
    r"(?:呀|啊|呢|吗|来着)?"
)
_RELATION = re.compile(
    r"关系|家人|亲戚|搭档|伙伴|同事|同学|(?<!小)朋友|兄弟|姐妹|爸|妈|老婆|老公|"
    r"女友|男友|对象|队友|导师|是谁(?!帮|替|给|负责|带|做|在|提|把)|认识|friend|partner|family"
)
# A close embedding can identify an event without supplying the requested
# value. Only constrain unambiguous, single-field questions. Keep the value
# patterns broad enough to cover alternate units and natural wording.
_BRAND_QUERY = re.compile(
    r"(?:是|用的|用)?(?:哪(?:个|一?家)|什么|啥)(?:品牌|牌子)|(?:牌子|品牌)(?:是|叫)(?:什么|啥)"
)
_BRAND_VALUE = (
    r"品牌|牌子|牌的|型号|厂商|出品|制造|旗下|[a-z]{2,}|[「“《]|"
    r"(?:用的是|选的是|来自|产自|认准|牌为|牌是)[\u3400-\u9fff]{2,}|"
    r"(?:换成|选用|买了|入手|购入|用|是)(?:了|一[台个把双支])?[\u3400-\u9fff]{2,8}的"
)
_VALUE_HINTS = (
    (
        r"(?:哪个|什么|啥)型号|型号(?:是|叫)(?:什么|啥)",
        r"型号|款式|系列|[a-z]+[- ]?\d+|\d+[- ]?[a-z]+|[「“《]",
    ),
    (
        r"(?:哪(?:一)?[趟次班]|几号)(?:航班|列车|火车|高铁|动车)|航班号|车次号?",
        r"(?:航班|列车|车次|高铁|动车|班机|航线)|[a-z\d]{1,3}[- ]?\d{2,5}",
    ),
    (
        r"哪(?:一)?(?:家|所)(?:医院|诊所)|在哪(?:里|儿)?就诊",
        r"医院|门诊|诊所|卫生院|就医|就诊|看病|急诊|入院|住院|治疗",
    ),
    (
        r"(?:多大|多少|几(?:百|千))(?:的|钱的?)?(?:红包|礼金|份子钱|奖金|补贴|定金|押金)|"
        r"(?:红包|礼金|份子钱|奖金|补贴|定金|押金).{0,5}(?:多大|多少|几(?:百|千))",
        r"\d|[零一二两三四五六七八九十百千万]+(?:元|块|万|百|千)|免收|没(?:有)?给|没(?:有)?送|未付|没收",
    ),
    (
        r"(?:哪(?:一)?年|哪天|何时|什么时候).{0,4}(?:买|购入|购买|入手|下单)|"
        r"(?:买|购入|购买|入手|下单)(?:的)?(?:时间|日期|年份)(?:是|为|在|哪|[?？]|$)",
        r"买|购|入手|下单|订货|预订|添置|置办|淘到|二手收|送的|赠送",
    ),
    (
        r"(?<![a-z])ip(?:v[46])?\s*(?:地址)?(?:是|为|多少|呢|[?？]|$)",
        r"(?:\d{1,3}\.){3}\d{1,3}|(?:[\da-f]{0,4}:){2,}[\da-f:]+",
    ),
    (
        r"(?:号码|编号|序列号|邮编|座位号|端口号?)(?:是|有|为|多少|几|呢|[?？]|$)",
        r"\d|[零〇一二三四五六七八九十百]{2,}|号码|编号|序列号|邮编|座位|端口",
    ),
    (
        r"(?:哪一?|几)(?:路(?:公交|巴士|车)|号线)",
        r"公交|巴士|地铁|专线|快线|线路|[a-z\d一二三四五六七八九十百]+(?:路|号线)",
    ),
    (r"(?:几|多少)(?:公里|千米|米远)", r"米|公里|里程|km|英里|步数|\d\s*m\b"),
    (r"(?:几|多少)(?:公斤|千克|斤)", r"公斤|千克|斤|重量|体重|kg|克|磅"),
    (
        r"(?:几|多少)岁|今年多大",
        r"岁|年龄|出生|生于|年生|生辰|生日|后生|[零一二三四五六七八九\d]{2}后",
    ),
    (
        r"什么颜色|什么色|哪个色系|哪种颜色",
        r"色|红|橙|黄|绿|青|蓝|紫|白|黑|灰|粉|棕|褐|靛|金|银",
    ),
    (
        r"(?:拿|得|获).{0,4}(?:什么奖|哪种奖|第几名)|排名第几|第几名",
        r"奖|名次|排名|金牌|银牌|铜牌|冠[军亚]|亚军|季军|第一|第[二三四五六七八九十\d]+|落选|淘汰|未获",
    ),
)
# Unlike search tokens, these identifiers must retain order and separators.
IDENTIFIER = re.compile(
    r"(?<![a-z0-9.])(?:v?(\d+(?:\.\d+){2,3})|([a-z]{1,16}[-_]?\d{2,}[a-z0-9]*))(?![a-z0-9]|\.\d)"
)
_REFERENCE_NUMBER = re.compile(
    r"(?:工单号?|订单号?|编号|单号|序列号|错误码)\s*(?:是|为|[:#])?\s*([0-9]{2,20})(?![a-z0-9])"
)
_SPOKEN = re.compile(
    r"提过|聊过|提到|讨论过|说过|讲过|说的|聊的|谈到|说了|聊了|发过|发了"
)
# Explicitly requested properties can be much narrower than the subject.
# Keep this separate from quoted names and IDs, which are hard constraints.
_FIELD = re.compile(
    r"(?:(?:的是?|是|为)哪一?(?:家|个|款|种|所|位|台|条|本|门|支|部)\s*"
    r"(?P<object>[\w +.-]{2,18}?)|的"
    r"(?P<property>[\w +.-]{2,10}?)(?:是谁|是什么|是啥|叫什么(?:名字)?))"
    r"(?:来着|呢|吗|呀|啊)?[?？。!！]*$"
)
_ATTRIBUTE = (
    (r"喝|饮品|饮料|奶茶|咖啡|果汁|drink|coffee|beverage", "preference.drink"),
    (r"吃|食物|饮食|口味|忌口|菜系|美食|烘焙|爱烤|food|meal", "preference.food"),
    (r"颜色|色系|配色|colou?r", "preference.color"),
    (r"软件|工具|编辑器|开发环境|编程语言|editor|tool", "preference.tool"),
    (r"生日|birthday", "profile.birthday"),
    (r"叫我|称呼|昵称|小名", "profile.address"),
    (r"叫什么|名字|姓名|真名|本名|我叫|my name", "profile.name"),
    (
        rf"城市|我{_PERSON_TIME}居?住|家乡|来自|常住地|住址|住处|定居|居住地|家在哪|city",
        "profile.city",
    ),
    (r"工作|职业|job", "profile.job"),
)
# Category words may be paraphrased in a fact, e.g. "外语" and "学西班牙语".
# Each candidate must still match a compatible wording or exact query terms.
_TOPICS = (
    (
        r"兴趣|爱好|迷上|着迷",
        r"兴趣|爱好|迷上|着迷|爱上了|喜欢|偏爱|中意",
        ("preference",),
    ),
    (
        r"技能|擅长|拿手|特长|会什么",
        r"擅长|拿手|精通|会[说弹唱讲画]|特长|技能",
        ("fact", "profile"),
    ),
    (
        r"噩梦|恶梦|nightmare|bad dream",
        r"噩梦|恶梦|nightmare|bad dream",
        ("emotion", "episode"),
    ),
    (
        r"睡眠|睡得|睡的怎么样|睡着|做(?:了)?什么梦|梦到什么|sleep|dream",
        r"梦|睡|失眠|吓醒|nightmare|sleep|dream",
        ("emotion", "status", "episode"),
    ),
    (
        r"心情|情绪|感受如何|感受怎么样|mood|how (?:did i feel|was i feeling)",
        r"情绪|心情|焦虑|不安|低落|失落|委屈|开心|难过|兴奋|害怕|噩梦|恶梦|吓醒|紧张|孤独|沮丧|想哭|崩溃|高兴|烦躁|压力|emo|sad|anxious|lonely|happy|excited|scared|upset|stressed|depressed",
        ("emotion",),
    ),
    (
        r"母校|毕业院校|毕业学校|哪所(?:学校|大学|学院)",
        r"毕业|就读|读书|上学",
        ("important", "profile"),
    ),
    (r"兄弟姐妹|手足", r"哥哥|姐姐|妹妹|弟弟|独生|兄弟|姐妹", ("relation", "fact")),
    (r"宠物|养了什么|养的是", r"养了|我家养|领养|收养|宠物", ("fact", "episode")),
    (r"外语|学.{0,5}语言", r"(?:学|练|读).{0,10}(?:语|文)", ("working", "profile")),
    (
        r"景区|景点|旅行目的地|去了哪",
        r"去了|旅游|游览|参观|旅行|出发",
        ("episode", "important"),
    ),
    (
        r"拿奖|获奖|奖项|表彰|奖杯|什么奖|第几名",
        r"奖|冠军|亚军|季军|名次|第.{1,4}名",
        ("important", "episode"),
    ),
    (r"上线|发布|推出", r"上线|发布|推出|发行|上架", ("episode", "important")),
    (
        r"课程|什么课|上课|哪门课|有课",
        r"课|学科|培训|授课",
        ("episode", "working", "status"),
    ),
    (r"活动|志愿|义工", r"活动|参加|志愿|义工|参与", ("episode", "important")),
)
_NUM = r"[零〇一二两三四五六七八九十\d]{1,3}"
_YEAR = r"(?:(?:19|20)\d{2}|[前去今明后])年"
_MONTH = r"(?:[一二三四五六七八九]|十[一二]?|\d{1,2})月"
_MONTH_END = r"(?:(?:的)?最后一天|底|末)"
_QUOTED = re.compile(r"""[「『《“‘"]([^「」『』《》“”‘’"\n]{1,48})[」』》”’"]""")
# Require explicit qualifiers even when surrounding words match a broad slot.
# Only consider a bounded, named object in a non-comparative question.
_NAMED = (
    re.compile(
        r"(?:我的|我写的|我做的|开发的|设计的|我们做的|我开发的)([\u3400-\u9fffa-z0-9]{2,10}?)(?:项目|插件|应用|软件|课题)"
    ),
    re.compile(
        r"(?:去|到|在)(?:过|了)?([\u3400-\u9fff]{2,6}?)(?:旅行|旅游|出差|度假|读书|上学)"
    ),
    re.compile(
        r"(?:参加|报名|参与|出席)(?:过|了|的)?(?:那次|这次)?([\u3400-\u9fff]{2,10}?)(?:比赛|竞赛|赛|大会|庆典|节|典礼|演出|活动)"
    ),
    re.compile(
        r"(?:喜欢|讨厌|爱|偏爱|常|还)(?:喝|吃|用|看|听)的?\s*(?!的)([\u3400-\u9fffa-z0-9]{2,12}?)(?=是|吗|么|呢|[?，。]|$)"
    ),
)
_GENERAL_OBJECT = re.compile(
    r"哪|谁|什么|怎么|怎样|那里|那个|这个|上次|以前|新的|最早|过去|"
    r"饮料|饮品|食物|口味|咖啡|面条|零食|编程语言|软件|工具|编辑器|喜欢"
)
_DATE_TOKEN = (
    rf"(?<!\d)(?:19|20)\d{{2}}\.\d{{1,2}}\.\d{{1,2}}(?!\d)"
    rf"|(?<!\d)(?:(?:{_YEAR}|(?:19|20)\d{{2}}[-/])\s*)?{_NUM}\s*(?:月|[-/])\s*{_NUM}(?!\d)(?:\s*[日号])?"
    r"|(?:上上|上|这|本|下下|下)个?(?:星期|周|礼拜)[一二三四五六日天末1-7]?"
    r"|(?:星期|周|礼拜)[一二三四五六日天末1-7]"
    rf"|(?:上上|上|这|本|下下|下)个?月(?:\s*{_NUM}[日号]|{_MONTH_END})?"
    rf"|(?<!\d)(?:\d{{1,5}}|{_NUM})个?(?:天|日|周|月|年)[之以]?[前后]"
    rf"|(?<!\d)(?:{_YEAR})?{_MONTH}(?:{_MONTH_END})?"
    rf"|{_YEAR}|{DAY_PATTERN}"
)
_CALENDAR = re.compile(
    rf"(?:最近|近|过去)(?P<days>{_NUM})天(?:内)?"
    rf"|(?:从\s*)?(?P<first>{_DATE_TOKEN})"
    rf"(?:\s*(?:至|到|~|—)\s*(?P<last>{_DATE_TOKEN}|{_NUM}[日号]))?"
)
_DATE_FOLLOW = re.compile(
    rf"(?:那|那么|换成|再看看)?\s*(?P<period>{_CALENDAR.pattern})\s*(?:呢|呐|如何|怎么样)?[?！!。]*"
)
_FILLER = re.compile(
    r"我之前说过什么|记不记得|能不能|可不可以|还记得|记得|想不起来|记忆里|帮我|请问|"
    r"一下子|一下|告诉我|说一下|回忆|知道|想起来|想想|关于|请你|之前|以前|"
    r"当时|那天|那时|原来|先前|从前|后来|曾经|先后|上次|上回|那次|当初|"
    r"当年|原先|最初|目前|最近|现在|刚才|当前|过去|如今|最新|那个|这个|那件事|那件|"
    r"这件事|这件|那段|那种|事情|内容|信息|提到过|提过|提到|聊过|说过|谈过|说的|"
    r"讲过|讨论过|讨论|聊到|聊了|谈了|描述|什么时候|为什么|什么|哪里|哪儿|哪种|哪天|哪次|哪件|哪位|"
    r"哪个|哪款|哪些|怎么样|怎么|如何|应该|还有|然后|有没有|是不是|"
    r"多少|几次|何时|具体|详细|深入|原话|原文|证据|回顾|翻翻|历史|记录|"
    r"总结|经过|发生|咱们|自己|喜欢|最爱|偏好|偏爱|爱喝|爱吃|常喝|常吃|一直|常用|习惯|"
    r"比较|区别|对比|变化|改变|分别|一共|总共|名字|叫什么|叫啥|叫我|我们|你们|几只|一个|几个|本来|没做完|没完成|未完成|做完|"
    r"(?<=计划)做|(?<=语言)[写做]|记着|那个|来着|以后|现在|哪座|哪一|哪个|"
    r"是哪|哪门|哪所|哪台|哪杯|几号|几月|几日|哪颗|多少|什么样的|第几|"
    r"窗口|聊天|换个|平台|自称|角色下|纠正|是否|这个群|你这边|重新|正确|告诉|"
    r"最近一次|更新|这边|原本|新的|应当|写成|哪种|选哪|再猜|猜猜|记下|大家|群里|"
    r"[我你您请和与对是了过的就还也都很最吗呢吧呀啊嘛么谁在去有想要用给把从到及着跟被而让又]"
    r"|\b(?:i|me|my|our|do|you|the|a|of|from|and|is|was|did|how|what|who|where|"
    r"when|previously|tell|about|remember|recall|last time|like|prefer)\b"
)
_SKIP = frozenset(
    """干 嘛 吗 并 事 它 个 哪 该 吃 喝 叫 说 提 谈 点 好 那 这 他 她 么 想 为 当
    改 现 前 后 最 刚 啥 还 正 可 新 很 与 里 们 说 到 上 次 帮 讲 看 能 呢 什么
    做 买 学 一 想 养 最后 什么 喜欢 怎样 多 少 哪种 常 住 听 谁""".split()
)
_GENERIC = frozenset(
    """项目 事情 活动 地方 地点 时间 经历 事件 工作 话题 任务 计划 约定 软件
    那个 名称 记忆 信息 详情 饮品 饮料 食物 生日 朋友 关系 颜色 昵称 介绍 工具
    聊天 故事 图片 照片 截图 图里 说法 说了 参加 完成 之前 当时 约好 安排 目前
    饮食 称呼 城市 开发 承诺 还没 待办 习惯 相关 还喝 编程 程语 语言
    结果 名字 任务 打算 口味 现在 地方 一种 窗口 选 一杯 饮品 饮料 处理 办法 解决
    恢复 设置 调整 操作 使用 添加 更新 修改 提交 发送 变成 分享 群友 成员 准备 进展 问题 一般 提供""".split()
)


@dataclass(frozen=True, slots=True)
class Query:
    """Immutable request plan. History access never grants additional identity scopes."""

    original: str
    text: str
    intent: str
    words: tuple[str, ...]
    specific: frozenset[str]
    anchors: tuple[str, ...]
    kinds: tuple[str, ...]
    attribute: str
    budget: int
    start: float | None
    end: float | None
    historical: bool
    third_party: bool
    topic: str
    compare: bool
    complex: bool
    raw: bool
    personal: bool
    explicit: bool
    mention: bool
    speaker: bool = False
    other_sessions: bool = False
    own_reply: bool = False
    zone: str = ""
    excluded: tuple[int, ...] = ()
    summaries_only: bool = False
    omit_echo: bool = False
    named_subject: str = ""
    first_person: bool = False
    group_id: str = ""
    group_only: bool = False
    other_groups: bool = False
    required_value: str = ""
    identifiers: frozenset[tuple[str, str]] = frozenset()
    reference_number: str = ""
    field_terms: tuple[str, ...] = ()
    topic_keys: tuple[tuple[bytes, str], ...] = ()
    participant: str = ""
    multiple_questions: bool = False

    def where(self, access: Access, now: float, config: Settings) -> tuple[str, list]:
        """Produce one parameterized visibility filter shared by all retrieval paths."""
        grant, args = access.sql()
        retained, params = retained_sql(config, now)
        clauses = [grant, "m.valid_from<=?", "m.state<>'deleted'", retained]
        args.extend([now, *params])
        if self.group_id:
            # A source filter only intersects the normal grant, including the
            # requester list. Never use the privileged plugin lookup for tools.
            clauses.append(
                "m.group_id<>'' AND m.group_id=? AND m.platform_id=? AND m.adapter_id=? AND m.bot_id=?"
            )
            args.extend((self.group_id, *access.identity.principal[:3]))
        elif self.group_only:
            clauses.append("m.group_id<>''")
            if self.other_groups and access.identity.group_id:
                clauses.append("m.group_id<>?")
                args.append(access.identity.group_id)
        if self.participant:
            clauses.append(
                "m.persona_id=? AND m.source NOT IN ('window','admin_window') AND "
                "(m.user_id=? OR EXISTS (SELECT 1 FROM event_participants ep "
                "WHERE ep.memory_id=m.id AND ep.user_id=?)) "
                "AND m.subject NOT IN ('reported','assistant','context','image')"
            )
            args.extend(
                (access.identity.persona_id, self.participant, self.participant)
            )
        if self.other_sessions:
            who = access.identity
            if not who.source_session_id:
                return "(0)", []
            clauses.append(
                "m.persona_id=? AND m.source_session_id<>'' AND m.source_session_id<>?"
            )
            args.extend((who.persona_id, who.source_session_id))
        if self.speaker or self.first_person:
            clauses.append(f"(m.owner_id=? OR {participant_sql()} IS NOT NULL)")
            args.extend((access.identity.owner, access.identity.owner))
            if self.speaker:
                clauses.append("m.subject NOT IN ('assistant','dialogue','reported')")
            elif (
                not self.third_party
                and not self.mention
                and not re.search(
                    r"转述|提到|提过|说过|告诉|听说|聊到|谈到", self.original
                )
            ):
                clauses.append("m.subject<>'reported'")
        if self.named_subject:
            # A literal subject can only narrow already authorized records.
            # It never resolves to a principal, even for an exact nickname.
            clauses.append(
                "(lower(m.subject_name)=? OR (m.subject_name='' AND instr(lower(m.text),?)>0))"
            )
            args.extend([self.named_subject, self.named_subject])
        if self.own_reply:
            clauses.append("m.subject IN ('assistant','dialogue')")
        elif (
            not self.third_party
            and not self.named_subject
            and {"profile", "preference"}.intersection(self.kinds)
        ):
            clauses.append("m.subject NOT IN ('assistant','dialogue','reported')")
        if not access.admin:
            # Another persona's answer must never become a first-person recollection.
            clauses.append(
                "(m.subject NOT IN ('assistant','dialogue') OR m.persona_id=?)"
            )
            args.append(access.identity.persona_id)
        if self.excluded:
            marks = ",".join("?" for _ in self.excluded)
            clauses.append(f"m.id NOT IN ({marks})")
            args.extend(self.excluded)
        if not self.historical:
            clauses.extend(
                [
                    "m.state NOT IN ('expired','superseded')",
                    "(m.valid_to IS NULL OR m.valid_to>?)",
                ]
            )
            args.append(now)
        for op, bound in ((">=", self.start), ("<", self.end)):
            if bound is None:
                continue
            clock = "m.valid_from" if self.mention else "m.event_at"
            if (
                self.mention
                and (self.first_person or self.speaker)
                and not self.own_reply
            ):
                # An exchange can span midnight. For a first-person question the
                # last speaker in the exchange is not necessarily the requester.
                clock = (
                    "COALESCE((SELECT s.said_at FROM event_speakers s "
                    "WHERE s.memory_id=m.id AND s.owner_id=?),m.valid_from)"
                )
                args.append(access.identity.owner)
            clauses.append(f"{clock}{op}?")
            args.append(bound)
        return " AND ".join(clauses), args


def _period(token: str, now: float, zone: str, future: bool) -> tuple[float, float]:
    try:
        stamp = event_time(
            token,
            now,
            future=future,
            zone=zone,
        )
        first = datetime.fromtimestamp(stamp, calendar_zone(zone))
        if stamp == now and any(
            (first.hour, first.minute, first.second, first.microsecond)
        ):
            return now, now
        if re.fullmatch(rf"(?:{_NUM}|\d{{1,5}})年[之以]?[前后]", token):
            first = first.replace(month=1, day=1)
            last = first.replace(year=first.year + 1)
        elif re.fullmatch(rf"(?:{_NUM}|\d{{1,5}})个?月[之以]?[前后]", token):
            first = first.replace(day=1)
            last = first.replace(
                year=first.year + (first.month == 12), month=first.month % 12 + 1
            )
        elif re.fullmatch(_YEAR, token):
            last = first.replace(year=first.year + 1)
        elif token.endswith(("周", "星期", "礼拜")):
            last = first + timedelta(days=7)
        elif token.endswith(("周末", "星期末", "礼拜末")):
            last = first + timedelta(days=2)
        elif token.endswith("月"):
            last = first.replace(
                year=first.year + (first.month == 12), month=first.month % 12 + 1
            )
        else:
            last = first + timedelta(days=1)
        return first.timestamp(), last.timestamp()
    except (ValueError, OverflowError, OSError):
        return now, now


def _interval(text: str, now: float, zone: str) -> tuple[float, float] | None:
    found = _CALENDAR.search(text)
    if not found:
        return None
    if days := found["days"]:
        # Include today and do calendar arithmetic in the conversation zone.
        before = event_time(days + "天前", now, zone=zone)
        tz = calendar_zone(zone)
        today = datetime.fromtimestamp(now, tz).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if before >= today.timestamp():
            return now, now
        first = datetime.fromtimestamp(before, tz) + timedelta(days=1)
        return first.timestamp(), (today + timedelta(days=1)).timestamp()
    future = bool(_PLAN.search(text) and not _PAST.search(text))
    left, right = found["first"], found["last"]
    first, stop = _period(left, now, zone, future)
    if not right or first >= stop:
        return first, stop
    if re.fullmatch(rf"{_NUM}[日号]", right):
        if "月" not in left:
            return now, now
        right = left.partition("月")[0] + "月" + right
    elif re.fullmatch(r"(?:周|星期|礼拜)[一二三四五六日天末1-7]", right):
        if shift := re.match(r"(上上|上|本|这|下下|下)个?(?:周|星期|礼拜)", left):
            right = shift[1] + right
    last, end = _period(right, now, zone, future)
    return (first, end) if last < end and first < end else (now, now)


def date_followup(text: str, recent: Sequence[str]) -> tuple[str, str] | None:
    """Recover a question and replacement date before resolving its group.

    Args:
        text: Current user turn, before any tool-generated keywords.
        recent: Previous turns from the same speaker and thread.

    Returns:
        A prior question and its replacement period, or None for a new topic.
    """
    match = _DATE_FOLLOW.fullmatch(normalize(clean(text)[:180]).strip())
    if not match:
        return None
    for raw in reversed(recent[-4:]):
        prior = clean(raw)[:240]
        value = normalize(prior).strip()
        if _DATE_FOLLOW.fullmatch(value):
            continue
        if (
            not value
            or len(_CALENDAR.findall(value)) > 1
            or not (
                _HINT.search(value)
                or re.search(r"说了|聊了|做了|发生|讨论|群|[?]", value)
            )
        ):
            return None
        return prior, match["period"]
    return None


def analyze(
    text: str,
    *,
    recent: Sequence[str],
    now: float,
    limit: int,
    explicit: bool,
    start: float | None,
    end: float | None,
    speaker: bool = False,
    other_sessions: bool = False,
    group_id: str = "",
    group_scope: str = "",
    user_question: str = "",
    excluded: tuple[int, ...] = (),
    summaries_only: bool = False,
    omit_echo: bool = False,
    zone: str = "",
) -> Query:
    """Choose a query, calendar window, eligible versions and scene token cap.

    Args:
        text: Current message.
        recent: Prior messages already authorized by the host, oldest first.
        now: Unix reference time for deterministic evaluation.
        limit: Effective hard cap including all wrappers.
        explicit: User requested recall via a command or tool.
        start: Optional inclusive event timestamp.
        end: Optional exclusive event timestamp.
        speaker: Require the current authenticated account, including for shared grants.
        other_sessions: Exclude the active AstrBot UMO from authorized sources.
        group_id: Additional exact group filter, independent of topic keywords.
        group_scope: Restrict an unnamed request to groups or to other groups.
        user_question: Source-stripped user question when the tool provided a topic.
        excluded: Previously displayed IDs in this event only.
        summaries_only: Use event time for explicit tool date bounds.
        zone: AstrBot timezone for this request.
        omit_echo: Skip repeated statements during chat unless verification was requested.

    Returns:
        A local plan, with zero budget for messages that need no memory.
    """
    original = clean(text)[:768]
    compact = re.sub(r"[\W_]+", "", normalize(original))
    literal = normalize(clean(user_question)[:768]) if user_question else ""
    skip = (
        not compact
        or compact in _SMALL
        or casual(compact)
        or bool(_BOT_IDENTITY.fullmatch(compact))
        or bool(_BOT_PROFILE.fullmatch(compact))
        or bool(literal and _BOT_PROFILE.fullmatch(re.sub(r"[\W_]+", "", literal)))
        or bool(_ACK.fullmatch(compact))
        or bool(re.fullmatch(r"[好嗯啊哦哎哈嘿呵哇嚯诶啦噢呃唔呀哒]+|[6]+", compact))
    )
    myself = bool(
        re.fullmatch(
            r"(?:你)?(?:还|仍然|是否还)?(?:记得|记住|认识)我(?:是谁)?(?:吗|么|嘛|呀|呢)?|"
            r"关于我(?:你)?(?:知道|记得|了解)什么|doyou(?:still)?rememberme",
            compact,
        )
    )
    short = re.sub(r"[\W_]+", "", _CALENDAR.sub("", normalize(original)))
    own_reply = bool(_REPLY.search(short)) and not speaker and not myself
    speaker = (
        speaker
        or myself
        or bool(
            re.fullmatch(
                r"(?:还记得|你还记得)?(?:我(?:自己)?(?:之前|上次|刚才|当时|上回|最近)?|(?:之前|上次|刚才|当时|上回|最近)我)(?:都)?(?:说|讲|提)(?:了|过|些){0,3}(?:什么|啥)(?:来着|吗|呢)?",
                compact,
            )
        )
    )
    group_only = bool(group_id or group_scope)
    browse = myself or ((speaker or other_sessions or group_only) and not original)
    if browse:
        explicit = True
        skip = False
    open_recap = bool(_OPEN_RECAP.fullmatch(short)) and (
        group_only
        or bool(_PERSONAL.search(compact))
        or "群" in short
        or short != compact
    )
    if open_recap:
        explicit = True
    follow = bool(
        _FOLLOW.fullmatch(compact)
        or (
            recent
            and len(compact) <= 15
            and (_FOLLOW.fullmatch(short) or _SHORT.fullmatch(short))
        )
    )
    recap = bool(_RECAP.fullmatch(compact))
    broad = not (recap or open_recap) and compact in {"我说过什么", "之前说了什么"}
    enhanced = original
    if follow or broad:
        for previous in reversed(recent[-4:]):
            hint = clean(previous)[:180]
            key = re.sub(r"[\W_]+", "", normalize(hint))
            if (
                not key
                or key == compact
                or key in _SMALL
                or _ACK.fullmatch(key)
                or _FOLLOW.fullmatch(key)
            ):
                continue
            enhanced += " " + hint
            break
    value = normalize(enhanced)
    tool_bounds = summaries_only and (start is not None or end is not None)
    date_match = _CALENDAR.search(value)
    literal_time = bool(
        date_match
        and (
            (
                re.fullmatch(r"(?:周|星期|礼拜)[一二三四五六日天末1-7]", date_match[0])
                and (_HABITUAL.search(value) or _PLAN.search(value))
            )
            or (
                follow
                and date_match[0] in normalize(original)
                and date_match[0] in value[len(normalize(original)) :]
            )
        )
    )
    # A recurring date is a profile value, not permission to read an old
    # version. "In April I said ..." is still a dated statement lookup.
    if (
        date_match
        and re.search(r"生日|出生日期|纪念日|birthday|anniversary", value)
        and not re.search(
            r"提过|聊过|提到|讨论过|说过|讲过|说的|聊的|谈到|庆祝|参加|送了|举办",
            value[date_match.end() :],
        )
    ):
        literal_time = True
    window = None if literal_time else _interval(value, now, zone)
    mention = recap or bool(
        window
        and date_match
        and start is None
        and end is None
        and _SPOKEN.search(value[date_match.end() :])
    )
    if literal and not tool_bounds and (asked := _CALENDAR.search(literal)):
        # A keyword-only tool call must not widen a single dated statement
        # lookup. Do not guess the intended date of a multi-period question.
        if not _CALENDAR.search(literal, asked.end()) and _SPOKEN.search(
            literal[asked.end() :]
        ):
            stated = _interval(literal, now, zone)
            if stated:
                window = (
                    (max(stated[0], window[0]), min(stated[1], window[1]))
                    if window
                    else stated
                )
                mention = True
    if window is not None:
        start = max(window[0], start) if start is not None else window[0]
        end = min(window[1], end) if end is not None else window[1]
    timed = start is not None or end is not None
    untimed = _CALENDAR.sub(" ", value)
    compare = bool(_COMPARE.search(untimed))
    history = (
        compare
        or recap
        or bool(
            (_PAST.search(untimed) or (timed and end is not None and end <= now))
            and not _NOW.search(untimed)
        )
    )
    explicit = explicit or bool(_HINT.search(value))
    raw = bool(_RAW.search(value))
    multiple_questions = bool(
        re.search(r"[，、,；;]|以及|还|同时|分别", original)
        and len(_QUESTION_WORD.findall(original)) >= 2
    )
    complex_query = (
        compare
        or multiple_questions
        or bool(
            _MULTI.search(value)
            or _DETAIL.search(value)
            or re.search(r"[?？][^?？]*\w[^?？]*[?？]", original)
        )
    )
    personal = explicit or history or bool(_PERSONAL.search(value))
    third_party = bool(_THIRD.search(value) or (literal and _THIRD.search(literal)))
    named_subject = ""
    # A request such as "tell me about Lin" does not make the caller its subject.
    first_person = any(
        re.search(
            r"(?<![帮替给让向])我(?!们|想知道|想听|想了解|想问|问一下|记得|想看看|要查)"
            r"|\b(?:my|mine)\b",
            _QUESTION_LEAD.sub("", normalize(question)),
        )
        for question in (original, user_question)
        if question
    )
    if (
        not browse
        and not own_reply
        and (
            named := _NAMED_SUBJECT.search(_QUESTION_LEAD.sub("", literal))
            or _NAMED_SUBJECT.search(_QUESTION_LEAD.sub("", untimed))
        )
    ):
        candidate = named[1]
        if (
            not _FILLER.search(candidate)
            and not _HABITUAL.search(candidate)
            and not re.search(
                r"本人|一般|有时|常常|会不会|不再|改成|[按把让给的]$", candidate
            )
            and candidate
            not in {
                "最",
                "爱",
                "不",
                "能",
                "常",
                "可以",
                "他",
                "她",
                "它",
                "比较",
                "经常",
                "大家",
                "这次",
                "那次",
                "以前",
                "之前",
                "上次",
                "现在",
                "当时",
                "最新",
            }
        ):
            named_subject = candidate
    if owner := re.search(
        r"([\u3400-\u9fffa-z0-9]{1,14})的(?:姓名|名字|生日|住址|昵称|职业|喜好|口味)",
        untimed,
    ):
        holder = _FILLER.sub(" ", re.split(r"本人|自己|我|咱", owner[1])[-1]).strip()
        if holder and not re.search(
            r"真实|完整|中文|英文|日历|公历|农历|公开|亲口|填写|登记|提供|上报|原本|修改后|改过",
            holder,
        ):
            third_party = True
    topic, topic_kinds = next(
        (
            (fact, eligible)
            for pattern, fact, eligible in _TOPICS
            if re.search(pattern, value)
        ),
        ("", ()),
    )
    kinds: tuple[str, ...] = ()
    attribute = next(
        (key for pattern, key in _ATTRIBUTE if re.search(pattern, value)), ""
    )
    if _OLD_USER_ADDRESS.search(value):
        intent, cap, kinds, attribute = (
            "对话中的旧称",
            380,
            ("episode",),
            "episode.user_address",
        )
    elif _OLD_ADDRESS.search(value):
        intent, cap, kinds, attribute = (
            "对话中的旧称",
            380,
            ("episode",),
            "episode.address",
        )
    elif (
        "安排" in value
        and re.search(r"一般|平时|平常|常常|通常|每天|每周|日常|定期", value)
        and not _PLAN.search(value.replace("安排", ""))
        and re.search(r"时间|几时|几点|什么时候|如何|怎么|哪天", value)
    ):
        # Routines describe recurring behavior, not pending commitments.
        intent, cap = "日常安排", 500
        topic = topic or r"日程|时刻表|时间表|安排|作息|排班|每天|平时|通常|工作日"
    elif _PLAN.search(value) and not (
        complex_query and not _PLAN.search(re.sub("进度|进展", "", value))
    ):
        intent, cap, kinds = "约定与计划", 500, ("plan",)
        if timed and re.fullmatch(
            r"(?:我|我们)?(?:都|还)?(?:有)?(?:什么|啥|哪些)?安排(?:吗|呢)?", short
        ):
            kinds = ("plan", "status")
            topic = r"上[早晚夜白]?班|去公司|去学校|上课|加班|排班|值班|出差|没(?:有)?课|休息|调休|[放请休]假"
    elif (
        _PREF.search(value)
        or (compare and attribute.startswith("preference."))
        or (
            not timed
            and re.search(
                r"(?:点|选|尝|喝).{0,8}(?:一杯|喝的|饮料|饮品)|编辑器|常用工具", value
            )
        )
    ):
        intent, cap, kinds = "用户偏好", 380, ("preference",)
    elif _PERSON.search(value) and not third_party:
        intent, cap, kinds = "人物资料", 380, ("profile",)
    elif _RELATION.search(value):
        intent, cap, kinds = "人物关系", 400, ("relation",)
    elif history or timed or raw:
        intent, cap = "历史事件" if not timed else "时间查询", 680
    elif len(compact) < 5 and not personal and not topic:
        intent, cap = "简短交流", 160
    else:
        intent, cap = "普通交流", 400
    if not kinds and topic_kinds:
        kinds = topic_kinds
    if not any(attribute.startswith(k + ".") for k in kinds):
        attribute = next(
            (
                key
                for pattern, key in _ATTRIBUTE
                if any(key.startswith(k + ".") for k in kinds)
                and re.search(pattern, value)
            ),
            "",
        )
    if timed or history:
        cap = max(680, cap)
    if explicit:
        cap = max(cap, 2048)
        if intent in {"普通交流", "简短交流"}:
            intent = "主动回忆"
    if complex_query:
        intent, cap = ("今昔比较" if compare else "多条线索"), limit
    if follow:
        intent, cap = "短句追问", max(cap, 500)
    scrubbed = _FILLER.sub(" ", value if literal_time else _CALENDAR.sub(" ", value))
    words = (
        ()
        if recap
        else tuple(token for token in terms(scrubbed) if token not in _SKIP)[:18]
    )
    specific = frozenset(words) - _GENERIC
    anchors = tuple(
        dict.fromkeys(m.strip() for m in _QUOTED.findall(value) if terms(m))
    )[:6]
    if not anchors and not complex_query and not follow:
        for pattern in _NAMED:
            if (found := pattern.search(untimed)) and not _GENERAL_OBJECT.search(
                found[1]
            ):
                anchors = (found[1],)
                break
    if browse:
        words, specific, anchors, kinds, attribute, topic = (
            (),
            frozenset(),
            (),
            (),
            "",
            "",
        )
        intent, cap, mention, history, complex_query = (
            "其他会话" if other_sessions else "当前发言者",
            min(limit, 480),
            False,
            False,
            False,
        )
    if own_reply:
        intent, cap, mention, explicit = "自身回复", max(480, cap), True, True
        attribute, kinds = "", ()
        if recap or re.fullmatch(
            r"(?:还记得|记得|你还记得)?(?:之前|上次|当时|刚才|最近|上回|那天)?你(?:自己)?(?:之前|上次|当时|刚才|最近|上回|那天|怎么|都|还|跟我|对我|给我|是){0,4}"
            r"(?:说|讲|回|回复|回答|答应|承诺)(?:了|过|我|的|些){0,4}(?:什么|啥|哪句话|怎么说)?(?:来着|吗|呢|呀)?",
            short,
        ):
            words, specific, anchors = (), frozenset(), ()
            if re.search(r"答应|承诺", compact):
                topic = r"答应|承诺|约好|说好|我会|我来|我陪|我帮|我一定|我负责"
    group_only = group_only or (open_recap and "群" in short)
    if (open_recap or (group_only and not words)) and not (
        kinds or anchors or topic or own_reply
    ):
        words, specific = (), frozenset()
        intent, cap, mention = (
            "群聊回顾" if group_only else "发言回顾",
            limit,
            True,
        )
        if first_person:
            speaker = True
    if tool_bounds:
        mention = False
    if (
        skip
        or (follow and enhanced == original and not explicit)
        or (start is not None and end is not None and start >= end)
    ):
        intent, cap = "无需回忆", 0
    field_terms: tuple[str, ...] = ()
    required_value = ""
    reference_number = ""
    identifiers = frozenset()
    question_text = normalize(original)
    # A single total needs a quantity. A timeline or a list of events may
    # instead be answered by several records, each describing one occurrence.
    if (
        not (history or timed or raw or browse or multiple_questions or compare)
        and (not complex_query or re.search(r"一共|总共", question_text))
        and _COUNT.search(question_text)
    ):
        required_value = (
            _PEOPLE_VALUE if _HEADCOUNT.search(question_text) else _COUNT_VALUE
        )
    if not (complex_query or browse or recap) and re.search(
        r"(?:用|买|选|换|戴|穿|是)(?:的|了|的是)?哪(?:一)?款", question_text
    ):
        # A photograph or screenshot can be the subject of a product question.
        # A mention of the media alone says nothing about the product.
        required_value = (
            r"型号|品牌|款式|系列|[a-z]+[- ]?\d+|\d+[- ]?[a-z]+|[「“《]|"
            r"(?:用|选|换|买|戴|穿|配)(?:的|了|的是)?[\w -]{2,18}"
        )
    if not (complex_query or browse or recap or raw):
        if not re.search(r"或|还是|对比|区分|分别|、|\bor\b", literal or question_text):
            identifiers = frozenset(IDENTIFIER.findall(question_text))
            if literal and len(asked_codes := IDENTIFIER.findall(literal)) == 1:
                identifiers = identifiers.union(asked_codes)
            numbers = _REFERENCE_NUMBER.findall(literal or question_text)
            if len(numbers) == 1 and not re.search(
                r"\d\s*(?:[和与及,]|以及)\s*\d", literal or question_text
            ):
                reference_number = numbers[0]
                words = tuple(dict.fromkeys((reference_number, *words)))[:18]
                specific = frozenset(words) - _GENERIC
        required_value = next(
            (pattern for ask, pattern in _VALUE_HINTS if re.search(ask, question_text)),
            required_value,
        )
        if brand := _BRAND_QUERY.search(question_text):
            required_value = _BRAND_VALUE
            # Chinese product names often carry the brand directly before the noun.
            product = question_text[: brand.start()].rsplit("的", 1)[-1].strip()
            if 1 <= len(product) <= 12:
                required_value += (
                    r"|(?:用|选|买|换|入手|购入|戴|穿|配)(?:了|的|上|成|一[台部副把件双只]){0,3}"
                    r"(?!新的|新款|这个|这款|旧的)[\u3400-\u9fff]{2,8}(?:的)?"
                    + re.escape(product)
                )
        if not (attribute or anchors or follow or required_value) and (
            field := _FIELD.search(question_text)
        ):
            field_terms = tuple(
                term
                for term in terms(field["object"] or field["property"])
                if len(term) > 1 and term not in _GENERIC and term not in _SKIP
            )
    if (
        cap > 0
        and recent
        and not follow
        and enhanced == original
        and len(compact) <= 12
        and (
            _ELLIPSIS.fullmatch(compact)
            or (compact.endswith("的") and _SHORT.fullmatch(compact[:-1]))
        )
        and not (
            first_person
            or speaker
            or named_subject
            or group_only
            or anchors
            or attribute
            or identifiers
            or own_reply
            or timed
            or other_sessions
        )
    ):
        # Only borrow search terms from the immediate, authorized turn. It
        # must not enable a historical read or change the requested source.
        prior = clean(recent[-1])[:160].strip()
        if (
            len(prior) >= 5
            and not _TOPIC_SWITCH.search(original + prior)
            and not _ELLIPSIS.fullmatch(re.sub(r"[\W_]+", "", normalize(prior)))
        ):
            context = analyze(
                prior,
                recent=(),
                now=now,
                limit=limit,
                explicit=False,
                start=None,
                end=None,
                zone=zone,
            )
            if (
                context.budget
                and len(context.specific) >= 2
                and not (
                    context.start
                    or context.end
                    or context.own_reply
                    or context.group_only
                )
            ):
                enhanced = prior + " " + original
                words = tuple(dict.fromkeys((*context.words, *words)))[:18]
                specific = frozenset(words) - _GENERIC
                first_person, named_subject = (
                    context.first_person,
                    context.named_subject,
                )
                third_party = context.third_party
                anchors = context.anchors
                identifiers = context.identifiers
                reference_number = context.reference_number
                intent, cap = "短句追问", max(500, cap)
    return Query(
        original=original,
        text=enhanced,
        intent=intent,
        words=words,
        specific=specific,
        anchors=anchors,
        kinds=kinds,
        attribute=attribute,
        budget=max(0, min(limit, cap)),
        start=start,
        end=end,
        historical=history,
        third_party=third_party,
        named_subject=named_subject,
        first_person=first_person,
        topic=topic,
        multiple_questions=multiple_questions,
        compare=compare,
        complex=complex_query,
        raw=raw and not summaries_only,
        personal=personal,
        explicit=explicit,
        mention=mention,
        speaker=speaker,
        other_sessions=other_sessions,
        group_id=group_id,
        group_only=group_only,
        other_groups=group_scope == "other",
        required_value=required_value,
        identifiers=identifiers,
        reference_number=reference_number,
        field_terms=field_terms,
        topic_keys=probes(scrubbed, specific, anchors) if specific or anchors else (),
        own_reply=own_reply,
        zone=zone,
        excluded=excluded,
        summaries_only=summaries_only,
        omit_echo=omit_echo,
    )
