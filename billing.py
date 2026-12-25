"""Optional manually entered bill periods and like-for-like API-value comparisons."""
import csv
from datetime import date,datetime,time
from html import escape
import math
from pathlib import Path


def parse_period(start,end,amount,currency,fx_inr_per_usd=None):
    try:
        first=date.fromisoformat(start);last=date.fromisoformat(end)
        paid=float(amount)
    except (TypeError,ValueError,OverflowError):
        raise ValueError('Bill dates must be ISO dates and bill amount must be numeric')
    if last<=first or not math.isfinite(paid) or paid<=0:
        raise ValueError('Bill end must follow bill start and amount must be positive')
    currency=str(currency or '').upper()
    if currency not in ('USD','INR'):
        raise ValueError('Bill currency must be USD or INR')
    fx=None
    if currency=='INR':
        try:fx=float(fx_inr_per_usd)
        except (TypeError,ValueError,OverflowError):fx=None
        if fx is None or not math.isfinite(fx) or fx<=0:
            raise ValueError('INR bill comparison needs an explicit positive INR-per-USD rate')
    return dict(start=first.isoformat(),end=last.isoformat(),amount=paid,currency=currency,
                inr_per_usd=fx or '')


def save(path,row):
    path=Path(path)
    old=[]
    if path.exists():
        with path.open(newline='') as stream:old=list(csv.DictReader(stream,strict=True))
    key=(row['start'],row['end'],row['currency'])
    old=[r for r in old if (r.get('start'),r.get('end'),r.get('currency'))!=key]
    old.append(row);old.sort(key=lambda r:(r['start'],r['end']))
    with path.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=('start','end','amount','currency','inr_per_usd'),lineterminator='\n')
        writer.writeheader();writer.writerows(old)


def compare(calls,row):
    start=date.fromisoformat(row['start']);end=date.fromisoformat(row['end'])
    left=datetime.combine(start,time.min).timestamp()
    right=datetime.combine(end,time.min).timestamp()
    matched=[c for c in calls if left<=c['ts']<right]
    if not matched:return dict(available=False,reason='No retained local calls in the manual bill period',bill=row)
    if any(not c['known'] for c in matched):
        return dict(available=False,reason='Some calls in the bill period have no saved API price',bill=row,calls=len(matched))
    usd=sum(c['cost'] for c in matched)
    fx=float(row['inr_per_usd']) if row.get('inr_per_usd') else None
    api_value=usd if row['currency']=='USD' else usd*fx if fx else None
    return dict(available=True,bill=row,calls=len(matched),tokens=sum(c['total'] for c in matched),
                api_value=api_value,currency=row['currency'],difference=api_value-float(row['amount']))


def html(result):
    if not result:return ''
    bill=result['bill'];currency=escape(str(bill["currency"]))
    start=escape(str(bill["start"]));end=escape(str(bill["end"]))
    amount=f'{currency} {float(bill["amount"]):,.2f}'
    if not result['available']:
        return f'<p class="kpi-sub">Manual bill period {start} to {end}: {escape(str(result["reason"]))}.</p>'
    value=result['api_value'];delta=result['difference']
    fx=(f' at ₹{float(bill["inr_per_usd"]):g}/USD' if bill['currency']=='INR' else '')
    return (f'<div class="stat">Manual bill period {start} to {end}: paid {amount}; '
            f'{result["tokens"]:,} retained phone tokens across {result["calls"]:,} priced calls were worth '
            f'{currency} {value:,.2f} at saved API rates{fx} (difference {delta:+,.2f}). Each unit paid covered {value/float(bill["amount"]):,.2f} units of API value. '
            'This is an API-value comparison, not provider cost or a cash credit.</div>')
