"""Restart-safe daily tick. Approved versions only, advisory lock, no paid AI loop."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from zoneinfo import ZoneInfo
import asyncio
import logging
from sqlalchemy import and_,select,text
from app.security.sessions import Principal
from .projections import Views
from .analyst import notify_event,audit
log=logging.getLogger(__name__)

def skipped_ai(snapshot):
    from app.schemas.maintenance import ForecastResult
    return ForecastResult(schema_version=snapshot.schema_version,data_origin=snapshot.data_origin,result_id=uuid4(),run_id=uuid4(),
        snapshot_id=snapshot.snapshot_id,snapshot_sha256=snapshot.content_sha256,equipment_id=snapshot.equipment.equipment_id,
        binding_id=snapshot.binding_id,as_of=snapshot.as_of,method='ai',method_version='automatic-rule-only-v1',model_ref=None,
        status='unavailable',recommended_date=None,mandatory_due_date=snapshot.mandatory_due_date,runtime_due_at_hours=None,
        overdue=False,uncertainty=dict(kind='unknown',lower_date=None,upper_date=None,calibrated=False,note='AI не вызывается фоновым календарём'),
        explanation='Автоматический календарь выполняет утверждённый регламент. AI запускается отдельным пользовательским запросом.',
        warnings=['AI_NOT_REQUESTED_AUTOMATIC_RUN'],error_code='AI_NOT_REQUESTED_AUTOMATIC_RUN',elapsed_ms=0)

def tick(app):
    from .planning import generate_tasks,source_token,catalog_token
    from .source_revision_worker import process_pending_revisions
    try:
        process_pending_revisions(app)
    except Exception as exc:
        log.error('source_revision_worker_failed type=%s',type(exc).__name__)
    with app.state.factory() as session:
        models=app.state.models
        sites=models['sites'];members=models['site_memberships'];users=models['users']
        orders_model=models['work_orders'];reports_model=models['work_reports']
        for site in session.scalars(select(sites).where(sites.is_active)).all():
            now=datetime.now(timezone.utc);day=now.astimezone(ZoneInfo(site.timezone)).date()
            actor=session.execute(select(users,members).join(members,members.user_id==users.user_id).where(
                members.site_id==site.site_id,members.is_active,users.is_active).order_by((members.role=='chief_engineer').desc(),users.user_id)).first()
            if not actor:continue
            user,member=actor
            v=Views(session,models,Principal(user.user_id,site.site_id,member.role,user.full_name,user.email,site.name,site.timezone))
            # A transaction lock serializes downtime catch-up/overdue events across app instances.
            session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),{'key':f'overdue:{site.site_id}'})
            # Only due candidates; completed/cancelled and already-recorded orders are not loaded.
            overdue=session.scalars(select(orders_model).where(
                orders_model.site_id==site.site_id,orders_model.status.not_in(('completed','cancelled')),
                orders_model.regulatory_deadline_at.is_not(None),orders_model.regulatory_deadline_at<now,
                orders_model.overdue_since_at.is_(None),
            )).all()
            for order in overdue:
                order.overdue_since_at=order.regulatory_deadline_at
                audit(v,order,'overdue',dict(overdue_since=order.overdue_since_at),actor_type='system')
                notify_event(v,order,'overdue',('director','engineer','chief_engineer','dispatcher','technician','executor'))
            session.commit()
            # Submitted reports are filtered in SQL before any per-report checks.
            ready_reports=session.scalars(select(reports_model).join(
                orders_model,and_(orders_model.site_id==reports_model.site_id,
                                  orders_model.work_order_id==reports_model.work_order_id))
                .where(reports_model.site_id==site.site_id,reports_model.status=='submitted',
                       reports_model.submitted_at.is_not(None),
                       reports_model.submitted_at<=now-timedelta(seconds=60),
                       orders_model.status=='in_review')).all()
            for report in ready_reports:
                if not report.execution_context.get('photo_analysis_requested_at'):continue
                order=v.one('work_orders',work_order_id=report.work_order_id)
                if v.rows('ai_quality_checks',work_report_id=report.work_report_id):continue
                cls=models['work_orders']
                available=session.scalar(select(cls).where(cls.work_order_id==order.work_order_id).with_for_update(skip_locked=True))
                if available is None:continue
                author=v.one('users',user_id=report.submitted_by)
                who=Principal(author.user_id,site.site_id,'executor',author.full_name,author.email,site.name,site.timezone)
                revision=order.revision;task_id=order.work_order_id;session.commit()
                app.state.automatic_photo_review(task_id,revision,who)
            if member.role!='chief_engineer':continue
            plans=list(session.scalars(select(models['schedule_plans']).where(
                models['schedule_plans'].site_id==site.site_id,
                models['schedule_plans'].period_year==day.year,
                models['schedule_plans'].period_month==day.month,
                models['schedule_plans'].status=='approved')).all())
            if not plans:continue
            approved=max(plans,key=lambda p:p.revision)
            allowed=approved.source_snapshot.get('approved_rule_versions')
            binding_model=models['rule_equipment'];rule_model=models['maintenance_rules']
            current=sorted(str(rule_id) for rule_id,parameters in session.execute(
                select(binding_model.maintenance_rule_id,rule_model.schedule_parameters).join(
                    rule_model,and_(binding_model.site_id==rule_model.site_id,
                                    binding_model.system_id==rule_model.system_id,
                                    binding_model.maintenance_rule_id==rule_model.maintenance_rule_id))
                .where(binding_model.site_id==site.site_id,rule_model.publication_status=='published')).all()
                if not (parameters or {}).get('superseded_binding'))
            if allowed!=current or approved.source_snapshot.get('approved_catalog_token')!=catalog_token(v) or approved.source_snapshot.get('last_generation_day')==str(day):continue
            # One durable idempotency key for each local day and approved plan.
            from uuid import uuid5,NAMESPACE_URL
            key=uuid5(NAMESPACE_URL,f'fixrate:{site.site_id}:{approved.schedule_plan_id}:{day}')
            try:
                generate_tasks(v,day.year,day.month,key,source_token(v,day.year,day.month,now),None,forecast_provider=skipped_ai,approved_plan=approved)
                approved.source_snapshot=dict(approved.source_snapshot,last_generation_day=str(day));session.commit()
            except Exception as exc:
                session.rollback();log.error('scheduler_tick_failed site=%s type=%s',site.site_id,type(exc).__name__)

async def run(app):
    while True:
        try:await asyncio.to_thread(tick,app)
        except asyncio.CancelledError:raise
        except Exception as exc:log.error('scheduler_failed type=%s',type(exc).__name__)
        await asyncio.sleep(30)
