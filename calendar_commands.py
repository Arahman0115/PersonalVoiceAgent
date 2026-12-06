"""Parse spoken calendar requests without requiring a fixed word order.

Never submit an event here; the caller must preview and confirm it.
"""
import calendar
import re
from datetime import datetime, timedelta

HELP = 'Tell me what the event is, its date, and its time (including AM or PM).'
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if i}
WEEKDAYS = {name.lower(): i for i, name in enumerate(calendar.day_name)}
NUMBERS = dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(), range(20)))
NUMBERS.update({'twenty':20,'thirty':30,'forty':40,'fifty':50})
ORDINALS = dict(zip('first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth'.split(), range(1,21)))
ORDINALS['thirtieth'] = 30
for tens, base in [('twenty',20),('thirty',30),('forty',40),('fifty',50)]:
    for word,n in list(NUMBERS.items()):
        if 1 <= n <= 9:
            NUMBERS[tens+' '+word] = base+n
    for word,n in list(ORDINALS.items()):
        if 1 <= n <= 9:
            ORDINALS[tens+' '+word] = base+n


def alternatives(items):
    return '|'.join(re.escape(s).replace(r'\ ', r'[ -]') for s in sorted(items,key=len,reverse=True))

DAY_NUM = r'(?:\d{1,2}(?:st|nd|rd|th)?|'+alternatives({**NUMBERS,**ORDINALS})+r')'
HOUR = r'(?:\d{1,2}|'+alternatives({k:v for k,v in NUMBERS.items() if v<=23})+r')'
MIN = r'(?:\d{1,2}|oh[ -](?:'+alternatives({k:v for k,v in NUMBERS.items() if v<10})+r')|'+alternatives(NUMBERS)+r')'
MONTH = alternatives(MONTHS)
WEEKDAY = alternatives(WEEKDAYS)
DATE_RE = re.compile(r'(?<!\w)(?:(?:on|for)\s+)?(?P<date>day after tomorrow|today|tomorrow|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{4})?|(?:next\s+|this\s+)?(?:'+WEEKDAY+r')|(?:'+MONTH+r')\s+(?:the\s+)?'+DAY_NUM+r'(?:,?\s+\d{4})?|(?:the\s+)?'+DAY_NUM+r'\s+(?:of\s+)?(?:'+MONTH+r')(?:,?\s+\d{4})?)(?!\w)', re.I)
TIME_RE = re.compile(r'(?<!\w)(?:at\s+)?(?P<time>noon|midnight|'+HOUR+r'(?:(?::|\s+)(?:'+MIN+r'))?\s*(?:[ap]\.?\s*m\.?)(?!\w)|\d{1,2}:\d{2}(?:\s+(?:in the morning|in the afternoon|in the evening|at night))?(?![\w:])|(?:[01]?\d|2[0-3])\s*(?:in the morning|in the afternoon|in the evening|at night)|(?:'+HOUR+r')\s+(?:in the morning|in the afternoon|in the evening|at night))(?!\w)', re.I)
CALENDAR_RE = re.compile(r'\b(?:(?:on|to|in|into|onto|for)\s+)?(?:my\s+|the\s+)?(?:google\s+)?calendar\b', re.I)


def number(word):
    word=word.strip().lower().replace('-', ' ')
    word=re.sub(r'^oh ', '', word)
    if re.fullmatch(r'\d+(?:st|nd|rd|th)?', word):
        return int(re.match(r'\d+',word)[0])
    if word in NUMBERS: return NUMBERS[word]
    if word in ORDINALS: return ORDINALS[word]
    raise ValueError('I could not understand that number.')


def read_date(day, now):
    day=day.lower()
    if day in ('today','tomorrow','day after tomorrow'):
        return now.date()+timedelta(days=('today','tomorrow','day after tomorrow').index(day))
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',day):
        return datetime.strptime(day,'%Y-%m-%d').date()
    if re.fullmatch(r'\d{1,2}/\d{1,2}(?:/\d{4})?',day):
        pieces = list(map(int,day.split('/')))
        date = datetime(pieces[2] if len(pieces)==3 else now.year,pieces[0],pieces[1]).date()
        if len(pieces)==2 and date<now.date(): raise ValueError('That date has passed this year. Please specify the year.')
        return date
    weekday=day.removeprefix('next ').removeprefix('this ')
    if weekday in WEEKDAYS:
        delta=(WEEKDAYS[weekday]-now.weekday())%7
        return now.date()+timedelta(days=delta or 7)
    m=re.fullmatch(r'('+MONTH+r')\s+(?:the\s+)?('+DAY_NUM+r')(?:,?\s+(\d{4}))?',day)
    if m: month,d,year=m.groups()
    else:
        m=re.fullmatch(r'(?:the\s+)?('+DAY_NUM+r')\s+(?:of\s+)?('+MONTH+r')(?:,?\s+(\d{4}))?',day)
        if not m: raise ValueError('I could not understand the date.')
        d,month,year=m.groups()
    try:
        date=datetime(int(year or now.year),MONTHS[month],number(d)).date()
    except ValueError as exc:
        raise ValueError('That calendar date is not valid.') from exc
    if not year and date<now.date():
        raise ValueError('That date has passed this year. Please specify the year.')
    return date


def read_time(value):
    s=value.lower().strip().rstrip('.')
    if s=='noon': return 12,0
    if s=='midnight': return 0,0
    period=re.search(r'\s*([ap])\.?\s*m\.?$',s)
    phrase=re.search(r'\s+(in the morning|in the afternoon|in the evening|at night)$',s)
    if period:
        meridiem=period[1]; s=s[:period.start()].strip()
    elif phrase:
        meridiem='a' if phrase[1]=='in the morning' else 'p'; s=s[:phrase.start()].strip()
    else: meridiem=None
    m=re.fullmatch(r'('+HOUR+r')(?:(?::|\s+)('+MIN+r'))?',s,re.I)
    if not m: raise ValueError('I could not understand the time.')
    hour,minute=number(m[1]),number(m[2]) if m[2] else 0
    if not 0<=minute<=59: raise ValueError('Please specify a valid minute.')
    if meridiem:
        if not 1<=hour<=12: raise ValueError('Please specify a valid AM or PM time.')
        hour=hour%12+(12 if meridiem=='p' else 0)
    elif not 0<=hour<=23 or (1<=hour<=12 and not (':' in s and s.startswith('0'))):
        raise ValueError('Is that AM or PM? Please include it in the request.')
    return hour,minute


def parse_event(text, now=None):
    use_local=now is None or now.tzinfo is None
    now=(now or datetime.now()).astimezone() if use_local else now
    s=CALENDAR_RE.sub(' ',text.strip().strip(' .,!?'))
    s=re.sub(r'\s+',' ',s).strip()
    dates=list(DATE_RE.finditer(s)); times=list(TIME_RE.finditer(s))
    if not dates: raise ValueError('I heard your calendar request, but could not identify the date. Please include a day or date.')
    if not times: raise ValueError('I heard the date, but could not identify the time. Please include AM or PM, noon, or an unambiguous 24-hour time.')
    if len(dates)==2 and re.fullmatch(WEEKDAY,dates[0]['date'],re.I) and re.fullmatch(r'[ ,]+',s[dates[0].end():dates[1].start()]):
        date=read_date(dates[1]['date'],now)
        if date.weekday()!=WEEKDAYS[dates[0]['date'].lower()]: raise ValueError('The weekday and calendar date do not agree. Please specify the correct date.')
    elif len(dates)==1:
        date=read_date(dates[0]['date'],now)
    else: raise ValueError('I heard more than one date. Please specify one event start date.')
    if len(times)!=1: raise ValueError('I heard more than one time. Please specify one event start time.')
    hour,minute=read_time(times[0]['time'])
    # Remove only recognized scheduling fields; preserve the rest as the proposed title.
    for m in sorted([*dates,times[0]],key=lambda m:m.start(),reverse=True):
        s=s[:m.start()]+' '+s[m.end():]
    s=re.sub(r'\s+',' ',s).strip(' ,.;:-')
    # Polite scaffolding may occur on either side of the scheduling fields.
    prefix=r'^(?:(?:an?|the|my)\s+)?(?:reminder|event|appointment|calendar entry)\b\s*'
    for _ in range(4):
        s=re.sub(prefix,'',s,flags=re.I)
        s=re.sub(r'^(?:to|for|about|called|named|that says|that i need to|and|on|at|of)\b\s*','',s,flags=re.I).strip(' ,.;:-')
    s=re.sub(r'\s+(?:on|at|for|to|and|please)$','',s,flags=re.I).strip(' ,.;:-')
    if not s or len(s)>250: raise ValueError('What should I call the event? Please include the event name.')
    naive=datetime.combine(date,datetime.min.time()).replace(hour=hour,minute=minute)
    start=naive.astimezone() if use_local else naive.replace(tzinfo=now.tzinfo)
    if start.timestamp()<=now.timestamp(): raise ValueError('That time is in the past. Please choose a future time.')
    end=(naive+timedelta(minutes=30)).astimezone() if use_local else start+timedelta(minutes=30)
    return s,start,end
