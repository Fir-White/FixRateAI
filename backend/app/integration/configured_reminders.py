"""Explicit in-app reminders. Immutable delivery audit, mutable inbox, no orders."""
from datetime import UTC, datetime
import hashlib
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.security.sessions import role_is_enabled
from app.schemas.procurement import PurchaseDay
from .procurement_estimate import purchase_on
from .registry import lock_registry_catalog
from .reminder_settings import component_estimate

NOTICE_PREFIX='configured-reminder:'
AUDIT_ACTION='configured_reminder_sent'

# One scoped predicate shared by list/read/clear/delete. Match current settings
# and exact source revision, never just a client-supplied notification URL.
_VISIBLE="""
EXISTS (
 SELECT 1 FROM audit_events a
 JOIN site_memberships m ON m.site_id=a.site_id AND m.user_id=:configured_user
 JOIN users u ON u.user_id=m.user_id
 JOIN sites s ON s.site_id=m.site_id
 WHERE a.site_id=:configured_site AND a.action='configured_reminder_sent'
 AND a.after_snapshot->>'event_key'=maintenance_notifications.event_key
 AND a.after_snapshot->>'recipient_user_id'=CAST(:configured_user AS text)
 AND m.is_active AND u.is_active AND s.is_active AND m.role='chief_engineer'
 AND (
  (a.after_snapshot->>'kind'='procurement' AND EXISTS (
   SELECT 1 FROM procurement_reminder_settings cfg
   JOIN procurement_line_versions l ON l.site_id=cfg.site_id AND l.sheet_id=cfg.sheet_id
   JOIN equipment e ON e.site_id=l.site_id AND e.equipment_id=l.equipment_id
   WHERE cfg.site_id=a.site_id AND cfg.enabled AND cfg.recipient_user_id=:configured_user
   AND cfg.revision::text=a.after_snapshot->>'setting_revision'
   AND cfg.sheet_id::text=a.after_snapshot->>'sheet_id'
   AND l.source_key=a.after_snapshot->>'source_key'
   AND l.line_revision::text=a.after_snapshot->>'source_revision'
   AND l.active AND e.status<>'retired'
   AND NOT EXISTS (SELECT 1 FROM procurement_line_versions newer WHERE newer.site_id=l.site_id
     AND newer.sheet_id=l.sheet_id AND newer.source_key=l.source_key AND newer.line_revision>l.line_revision)
   AND (l.source->>'kind'<>'component' OR EXISTS (SELECT 1 FROM equipment_components c
     WHERE c.site_id=l.site_id AND c.component_id::text=l.source->>'component_id' AND c.removed_on IS NULL))
  ))
  OR (a.after_snapshot->>'kind'='component' AND EXISTS (
   SELECT 1 FROM component_reminder_settings cfg
   JOIN equipment_components c ON c.site_id=cfg.site_id AND c.component_id=cfg.component_id
   JOIN equipment e ON e.site_id=c.site_id AND e.equipment_id=c.equipment_id
   WHERE cfg.site_id=a.site_id AND cfg.enabled AND cfg.recipient_user_id=:configured_user
   AND cfg.revision::text=a.after_snapshot->>'setting_revision'
   AND c.component_id::text=a.after_snapshot->>'component_id'
   AND c.revision::text=a.after_snapshot->>'source_revision'
   AND c.removed_on IS NULL AND c.calendar_resource IS NOT NULL AND e.status<>'retired'
  ))
 )
)
"""


def visibility(site,user):
    return text(_VISIBLE).bindparams(configured_site=site,configured_user=user)


def navigation(session,site,user,events):
    if not events:return {}
    rows=session.execute(text("""SELECT after_snapshot FROM audit_events
        WHERE site_id=:site AND action=:action AND after_snapshot->>'recipient_user_id'=:user
        AND after_snapshot->>'event_key'=ANY(:events)"""),
        dict(site=site,action=AUDIT_ACTION,user=str(user),events=list(events))).scalars()
    return {r['event_key']:r['navigate_to'] for r in rows}


def _facts(session,site):
    procurement=session.execute(text("""SELECT cfg.revision AS setting_revision,cfg.recipient_user_id,
        s.sheet_id,s.draft_id,s.plan_revision,l.*,e.asset_code
        FROM procurement_reminder_settings cfg
        JOIN procurement_sheets s ON s.site_id=cfg.site_id AND s.sheet_id=cfg.sheet_id
        JOIN LATERAL (SELECT DISTINCT ON (source_key) * FROM procurement_line_versions
            WHERE site_id=s.site_id AND sheet_id=s.sheet_id ORDER BY source_key,line_revision DESC) l ON true
        JOIN equipment e ON e.site_id=l.site_id AND e.equipment_id=l.equipment_id
        WHERE cfg.site_id=:site AND cfg.enabled AND l.active AND e.status<>'retired'
        AND (l.source->>'kind'<>'component' OR EXISTS (SELECT 1 FROM equipment_components c
            WHERE c.site_id=l.site_id AND c.component_id::text=l.source->>'component_id' AND c.removed_on IS NULL))
        ORDER BY l.source_key"""),dict(site=site)).mappings()
    for row in procurement:
        day=PurchaseDay(day=row['purchase_day'],month_end_rule=row['purchase_month_end_rule']) if row['purchase_day'] is not None else None
        reminder=purchase_on(row['needed_on'],row['lead_time_months'],day)
        yield dict(kind='procurement',entity_id=row['sheet_id'],source_key=row['source_key'],sheet_id=str(row['sheet_id']),
            source_revision=row['line_revision'],setting_revision=row['setting_revision'],recipient=row['recipient_user_id'],
            target_on=row['needed_on'],reminder_on=reminder,
            navigate_to=f"/procurement?section=demand&draft={row['draft_id']}&plan_revision={row['plan_revision']}",
            message=f"Проверьте потребность «{row['name']}» ({row['asset_code']}): срок подготовки закупки {reminder:%d.%m.%Y}." if reminder else '')
    components=session.execute(text("""SELECT cfg.revision AS setting_revision,cfg.recipient_user_id,cfg.lead_time_months,
        cfg.reminder_day,cfg.reminder_month_end_rule,c.component_id,c.equipment_id,c.name,c.calendar_resource,
        c.removed_on,c.revision,e.asset_code FROM component_reminder_settings cfg
        JOIN equipment_components c ON c.site_id=cfg.site_id AND c.component_id=cfg.component_id
        JOIN equipment e ON e.site_id=c.site_id AND e.equipment_id=c.equipment_id
        WHERE cfg.site_id=:site AND cfg.enabled AND c.removed_on IS NULL AND e.status<>'retired'
        ORDER BY c.component_id"""),dict(site=site)).mappings()
    for row in components:
        day=PurchaseDay(day=row['reminder_day'],month_end_rule=row['reminder_month_end_rule'])
        estimate=component_estimate(row,row['lead_time_months'],day)
        yield dict(kind='component',entity_id=row['component_id'],component_id=str(row['component_id']),
            source_key=str(row['component_id']),source_revision=row['revision'],setting_revision=row['setting_revision'],
            recipient=row['recipient_user_id'],**{k:estimate[k] for k in ('target_on','reminder_on')},
            navigate_to=f"/equipment/{row['equipment_id']}?view=components&component={row['component_id']}",
            message=f"Подготовьте замену «{row['name']}» ({row['asset_code']}): расчётный срок {estimate['target_on']:%d.%m.%Y}." if estimate['target_on'] else '')


def _send_site(session,site,now):
    users=session.scalars(text("""SELECT user_id FROM users WHERE is_active AND user_id IN
        (SELECT user_id FROM site_memberships WHERE site_id=:site AND role='chief_engineer' AND is_active)
        ORDER BY user_id FOR SHARE"""),dict(site=site)).all()
    if not users:return 0
    recipients=set(session.scalars(text("""SELECT user_id FROM site_memberships WHERE site_id=:site
        AND user_id=ANY(:users) AND role='chief_engineer' AND is_active ORDER BY user_id FOR SHARE"""),
        dict(site=site,users=users)))
    lock_registry_catalog(session,site)
    timezone=session.scalar(text('SELECT timezone FROM sites WHERE site_id=:site AND is_active FOR SHARE'),dict(site=site))
    if timezone is None:return 0
    today=now.astimezone(ZoneInfo(timezone)).date()
    # Settings writers and all source writers take this catalog lock too.
    count=0
    for fact in _facts(session,site):
        due,reminder,recipient=fact['target_on'],fact['reminder_on'],fact['recipient']
        if recipient not in recipients or due is None or reminder is None or not reminder<=today<=due:continue
        identity=[fact['kind'],str(fact['entity_id']),fact['source_key'],due.isoformat(),reminder.isoformat(),str(recipient)]
        delivery=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
        event=f"{NOTICE_PREFIX}{delivery}:{fact['setting_revision']}:{fact['source_revision']}"
        snapshot={k:v for k,v in fact.items() if k not in ('message','recipient','entity_id')}
        snapshot.update(delivery_key=delivery,event_key=event,recipient_user_id=str(recipient))
        inserted=session.scalar(text("""INSERT INTO audit_events
            (audit_event_id,site_id,actor_type,entity_type,entity_id,action,after_snapshot)
            VALUES (:id,:site,'system',:entity,:source,:action,CAST(:snapshot AS jsonb))
            ON CONFLICT (site_id,(after_snapshot->>'delivery_key')) WHERE action='configured_reminder_sent'
            DO NOTHING RETURNING audit_event_id"""),
            dict(id=uuid4(),site=site,entity=fact['kind']+'_reminder',source=fact['entity_id'],action=AUDIT_ACTION,
                snapshot=json.dumps(snapshot,default=str)))
        if inserted is None:continue
        session.execute(text("""INSERT INTO maintenance_notifications(site_id,user_id,event_key,message)
            VALUES (:site,:user,:event,:message)"""),dict(site=site,user=recipient,event=event,message=fact['message']))
        count+=1
    return count


def send_configured_reminders(app,*,now=None):
    if not role_is_enabled('chief_engineer'):return 0
    now=now or datetime.now(UTC)
    if now.tzinfo is None:raise ValueError('Reminder clock must have an explicit timezone')
    with app.state.factory() as session:
        sites=session.scalars(text('SELECT site_id FROM sites WHERE is_active ORDER BY site_id')).all()
    count=0
    for site in sites:
        with app.state.factory.begin() as session:count+=_send_site(session,site,now)
    return count
