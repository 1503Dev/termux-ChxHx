"""峰谷时段（梁文峰时间 / 梁文谷时间）与余额不足提醒。

    PEAK_WINDOWS         高峰（双倍价格）时段，24 小时制，左闭右开，默认工作日
                         9:00-12:00、14:00-18:00
    WEEKEND_IS_VALLEY    双休日整天算低谷（True 时周六周日永远不是高峰）
    PEAK_LABEL           高峰时段的名字，默认「梁文峰时间」
    VALLEY_LABEL         其余时间的名字，默认「梁文谷时间」
    PEAK_NOTE            高峰时段提示语
    VALLEY_NOTE          工作日低谷提示语
    WEEKEND_NOTE         双休日提示语
    HEADER_TEMPLATE      时段提醒首行（%s = 时段名，%s = 价格说明）
    NEXT_SWITCH_TEMPLATE 下一次切换提示（%s = 下一时段名，%s = 时间，%s = 剩余时长）
    LOW_BALANCE_THRESHOLD 余额不足提醒阈值（元），默认 5
    LOW_BALANCE_TEXT     余额不足提醒文案（%s = 阈值，%s = 当前余额）
    TIME_SOURCE_BEIJING / TIME_SOURCE_LOCAL 时间来源标注

"""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# -- 可自由修改的常量 --------------------------------------------------------

BEIJING_TZ = timezone(timedelta(hours=8), "北京时间")

# 高峰时段 (开始时, 开始分, 结束时, 结束分)，左闭右开。
PEAK_WINDOWS = ((9, 0, 12, 0), (14, 0, 18, 0))
# 双休日整天按低谷算。
WEEKEND_IS_VALLEY = True

PEAK_LABEL = "梁文峰时间"
VALLEY_LABEL = "梁文谷时间"

PEAK_NOTE = "DeepSeek 双倍价格时段，非紧急任务建议等到%s再跑。" % VALLEY_LABEL
VALLEY_NOTE = "非高峰时段，正常价格。"
WEEKEND_NOTE = "双休日全天低谷，正常价格。"

HEADER_TEMPLATE = "时段提醒：%s（%s）"
NEXT_SWITCH_TEMPLATE = "下一次切换：%s · %s（%s）"
TIME_FORMAT = "%Y-%m-%d %H:%M"

TIME_SOURCE_BEIJING = "北京时间·联网"
TIME_SOURCE_LOCAL = "本机时间·未联网回退"

# 余额不足提醒
LOW_BALANCE_THRESHOLD = 5.0
LOW_BALANCE_CURRENCIES = ("CNY",)
LOW_BALANCE_TEXT = "余额不足 %s（当前 %s），请尽快充值，否则调用 API 会返回 402。"


# -- 时间解析 ----------------------------------------------------------------

def parse_http_date(value):
    """解析 HTTP `Date` 头（GMT 字符串），失败返回 None。"""
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def resolve_now(server_time=None, now=None):
    """返回 (时间, 来源标注)。

    - now 显式传入时直接用它（测试用，来源记为 TIME_SOURCE_LOCAL）；
    - 否则优先用 server_time（联网拿到的 UTC 时间）换算成北京时间；
    - 都没有（未联网）则回退到本机时间。
    """
    if now is not None:
        return now, TIME_SOURCE_LOCAL
    if server_time is not None:
        if server_time.tzinfo is None:
            server_time = server_time.replace(tzinfo=timezone.utc)
        return server_time.astimezone(BEIJING_TZ), TIME_SOURCE_BEIJING
    return datetime.now(), TIME_SOURCE_LOCAL


# -- 时段判断 ----------------------------------------------------------------

def is_peak(moment):
    """moment 是否落在双倍价格的高峰时段。"""
    if WEEKEND_IS_VALLEY and moment.weekday() >= 5:
        return False
    minutes = moment.hour * 60 + moment.minute
    for start_hour, start_minute, end_hour, end_minute in PEAK_WINDOWS:
        if start_hour * 60 + start_minute <= minutes < end_hour * 60 + end_minute:
            return True
    return False


def period_label(moment):
    """当前时段的名称（梁文峰时间 / 梁文谷时间）。"""
    return PEAK_LABEL if is_peak(moment) else VALLEY_LABEL


def next_switch(moment):
    """返回下一次时段切换的 (时间, 新时段名)；找不到时返回 None。"""
    current = is_peak(moment)
    candidates = []
    for day_offset in range(0, 9):
        base = (moment + timedelta(days=day_offset)).replace(
            hour=0, minute=0, second=0, microsecond=0)
        for hour, minute in _boundaries():
            candidates.append(base.replace(hour=hour, minute=minute))
    candidates.sort()
    for candidate in candidates:
        if candidate <= moment:
            continue
        if is_peak(candidate) != current:
            return candidate, (PEAK_LABEL if is_peak(candidate) else VALLEY_LABEL)
    return None


def _boundaries():
    """所有可能发生时段切换的整点时刻（含 0:00 与各时段起止点）。"""
    hours = {(0, 0)}
    for start_hour, start_minute, end_hour, end_minute in PEAK_WINDOWS:
        hours.add((start_hour, start_minute))
        hours.add((end_hour, end_minute))
    return sorted(hours)


def humanize_delta(delta):
    """把剩余时长写成人话：2 天 3 小时后 / 4 小时 10 分钟后 / 25 分钟后。"""
    total = int(max(0, delta.total_seconds()) // 60)
    days, rest = divmod(total, 1440)
    hours, minutes = divmod(rest, 60)
    if days:
        return "%d 天 %d 小时后" % (days, hours)
    if hours:
        return "%d 小时 %d 分钟后" % (hours, minutes)
    return "%d 分钟后" % max(1, minutes)


# -- 输出 --------------------------------------------------------------------

def build_report(balance=None, now=None):
    """整理当前峰谷时段信息，供 balance / chat 渲染。"""
    server_time = getattr(balance, "server_time", None)
    moment, source = resolve_now(server_time=server_time, now=now)
    peak = is_peak(moment)
    label = PEAK_LABEL if peak else VALLEY_LABEL
    if peak:
        note = PEAK_NOTE
    elif WEEKEND_IS_VALLEY and moment.weekday() >= 5:
        note = WEEKEND_NOTE
    else:
        note = VALLEY_NOTE

    lines = [
        HEADER_TEMPLATE % (label, "双倍价格" if peak else "正常价格"),
        "当前时间：%s（%s）" % (moment.strftime(TIME_FORMAT), source),
        note,
    ]
    next_moment = None
    next_label = ""
    switch = next_switch(moment)
    if switch:
        next_moment, next_label = switch
        lines.append(NEXT_SWITCH_TEMPLATE % (
            next_label,
            next_moment.strftime(TIME_FORMAT),
            humanize_delta(next_moment - moment),
        ))
    return {
        "peak": peak,
        "label": label,
        "note": note,
        "source": source,
        "moment": moment,
        "next_moment": next_moment,
        "next_label": next_label,
        "lines": lines,
        "warnings": low_balance_warnings(balance),
    }


def low_balance_warnings(balance):
    """余额不足 LOW_BALANCE_THRESHOLD 时返回提醒文案列表。"""
    warnings = []
    for info in getattr(balance, "infos", None) or []:
        currency = (getattr(info, "currency", "") or "").upper()
        if currency not in LOW_BALANCE_CURRENCIES:
            continue
        value = info.total_value() if hasattr(info, "total_value") else None
        if value is None or value >= LOW_BALANCE_THRESHOLD:
            continue
        warnings.append(LOW_BALANCE_TEXT % (
            "%s%g" % (info.symbol(), LOW_BALANCE_THRESHOLD),
            info.display_total(),
        ))
    return warnings
