"""Pure quantity/money grouping and explicit calendar lead time; no inferred norms."""
from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import json


def source_key(command):
    source=command.source.model_dump(mode='json')
    if source['kind']=='component':
        source.pop('occurrence_id',None)
    identity=dict(source=source,item_code=command.item_code,modification=command.modification,unit=command.unit)
    return hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def purchase_on(needed_on,lead_time_months,purchase_day):
    if needed_on is None or lead_time_months is None or purchase_day is None:
        return None
    index=needed_on.year*12+needed_on.month-1-lead_time_months
    year,month=divmod(index,12);month+=1
    if not 1<=year<=9999:
        return None
    last=monthrange(year,month)[1]
    if purchase_day.day>last and purchase_day.month_end_rule=='same_day':
        return None
    return date(year,month,min(last,purchase_day.day))


def _totals(rows):
    with localcontext() as context:
        context.prec=50
        # Sum rounded line amounts, never round a mixed-price average.
        known=sum(((Decimal(str(r['quantity']))*Decimal(str(r['unit_price']))).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            for r in rows if r['unit_price'] is not None),Decimal(0))
        missing=sum(r['unit_price'] is None for r in rows)
        return dict(line_count=len(rows),missing_price_count=missing,undated_count=sum(r['needed_on'] is None for r in rows),
            known_subtotal=f'{known:.2f}',total_amount=None if missing else f'{known:.2f}',currency='RUB')


def summarize(rows):
    rows=[r for r in rows if r['active']]
    groups={}
    for row in rows:
        month=str(row['needed_on'])[:7] if row['needed_on'] is not None else None
        key=(month,row['item_code'],row['modification'],row['unit'])
        groups.setdefault(key,[]).append(row)
    result=[]
    for (month,code,modification,unit),items in sorted(groups.items(),key=lambda pair:tuple(x or '' for x in pair[0])):
        totals=_totals(items);totals.pop('undated_count')
        quantity=sum((Decimal(str(r['quantity'])) for r in items),Decimal(0))
        result.append(dict(month=month,item_code=code,modification=modification,unit=unit,
            names=sorted({r['name'] for r in items}),quantity=f'{quantity:.3f}',**totals))
    return dict(totals=_totals(rows),groups=result)
