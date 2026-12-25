"""Conservative live allowance forecasts from comparable account readings."""
from datetime import datetime
import math

DAY = 86400


def _number(value):
    try:
        number=float(value)
    except (TypeError,ValueError):
        return None
    return number if math.isfinite(number) else None


def _timestamp(row):
    try:
        return datetime.fromisoformat(str(row['timestamp'])).timestamp()
    except (KeyError,TypeError,ValueError,OverflowError):
        return None


def _slope(points):
    x=[p[0] for p in points];y=[p[1] for p in points]
    xm=sum(x)/len(x);ym=sum(y)/len(y)
    denominator=sum((v-xm)**2 for v in x)
    if not denominator:return None
    return sum((a-xm)*(b-ym) for a,b in zip(x,y))/denominator*3600


def analyze(history,q,now,scope=None,live=True):
    result={}
    for key,label in (('short','five-hour'),('week','weekly')):
        used=_number(q.get(key));reset=_number(q.get(key+'_reset'))
        if not live or used is None or reset is None or not 0<=used<=100 or reset<=now:
            result[key]=dict(label=label,available=False,reason='Live meter is unavailable or expired')
            continue
        left=100-used;hours=(reset-now)/3600
        daily=left/(hours/24) if hours>=24 else None
        if not scope:
            result[key]=dict(label=label,available=False,reason='Account identity unavailable')
            continue
        candidates=[]
        for row in history:
            if str(row.get('live'))!='True' or row.get('quality')!='complete':continue
            if row.get('scope')!=scope:continue
            if q.get('plan') and row.get('plan')!=q.get('plan'):continue
            ts=_timestamp(row);value=_number(row.get(key));row_reset=_number(row.get(key+'_reset'))
            if ts is None or value is None or row_reset is None or ts>now or abs(row_reset-reset)>30:continue
            candidates.append((ts,value))
        candidates.sort()
        # Use the latest monotone segment. Counter drops and other resets end a sample.
        segment=[]
        for point in candidates:
            if segment and point[1]<segment[-1][1]:segment=[point]
            else:segment.append(point)
        span=segment[-1][0]-segment[0][0] if len(segment)>=2 else 0
        rate=_slope(segment) if len(segment)>=3 and span>=1800 else None
        if rate is not None and rate>0:
            exhaust_hours=left/rate
            projected=used+rate*hours
            if exhaust_hours<=hours:
                state='before_reset'
                remaining_at_reset=0
            else:
                state='after_reset'
                remaining_at_reset=max(0,100-projected)
        else:
            state='insufficient_sample'
            remaining_at_reset=None
            exhaust_hours=None
        result[key]=dict(label=label,available=True,used=used,remaining=left,
                         reset=reset,hours_until_reset=hours,remaining_points_per_day=daily,
                         reading_count=len(segment),sample_hours=span/3600,points_per_hour=rate,
                         hours_to_exhaustion=exhaust_hours,projected_remaining_at_reset=remaining_at_reset,
                         state=state)
    return result


def messages(forecasts):
    lines=[]
    for key in ('short','week'):
        row=forecasts.get(key,{})
        label=row.get('label','allowance')
        if not row.get('available'):
            lines.append(f'{label.title()}: no live reading, so remaining work is unavailable.')
            continue
        if row['state']=='before_reset':
            lines.append(f'{label.title()}: comparable account-meter readings imply exhaustion in about '
                         f'{row["hours_to_exhaustion"]:.1f} hours, before the reset in '
                         f'{row["hours_until_reset"]:.1f} hours. This is conditional on the recent drain rate.')
        elif row['state']=='after_reset':
            lines.append(f'{label.title()}: the recent drain rate projects about '
                         f'{row["projected_remaining_at_reset"]:.0f}% remaining at reset; this is conditional on '
                         'the measured activity continuing.')
        elif row['hours_until_reset']<24:
            lines.append(f'{label.title()}: {row["remaining"]:.0f}% remains until reset in '
                         f'{row["hours_until_reset"]:.1f} hours. The meter sample is too short for an exhaustion time.')
        else:
            lines.append(f'{label.title()}: {row["remaining"]:.0f}% remains over '
                         f'{row["hours_until_reset"]/24:.1f} days, about '
                         f'{row["remaining_points_per_day"]:.1f} percentage points per day. The meter sample is too short '
                         'for an exhaustion time.')
    return lines
