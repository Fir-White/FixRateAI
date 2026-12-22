"""Build immutable ML inputs from persisted, site-scoped execution facts."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import replace
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.schemas.maintenance import DraftPhotoReviewRequest, PhotoReviewRequest
from app.files import inspect_image, MAX_BYTES
from app.security.sessions import authenticate


logger = logging.getLogger(__name__)


def logged_error_code(code):
    allowed={"MODEL_NOT_READY","INSUFFICIENT_HISTORY","AI_INFERENCE_FAILED","TIMEOUT","PROVIDER_ERROR",
             "PROVIDER_BUSY","AI_BUSY","INVALID_RESPONSE","INVALID_AI_JSON","AI_SNAPSHOT_MISMATCH",
             "PHOTO_REVIEW_FAILED","INVALID_TIMEOUT","REQUEST_BUDGET_EXHAUSTED",
             "AITUNNEL_NOT_CONFIGURED","AITUNNEL_AUTH_FAILED","AITUNNEL_QUOTA_EXCEEDED","AITUNNEL_RATE_LIMITED",
             "AITUNNEL_MODEL_UNAVAILABLE","AITUNNEL_UNAVAILABLE","AITUNNEL_INVALID_REQUEST","AITUNNEL_INVALID_RESPONSE",
             "AITUNNEL_REDIRECT_REJECTED","AITUNNEL_MODEL_MISMATCH","AITUNNEL_TIMEOUT","AITUNNEL_FAILED","AITUNNEL_DATE_OUT_OF_RANGE","AITUNNEL_INSUFFICIENT_EVIDENCE",
             "LOCAL_VISION_UNAVAILABLE","LOCAL_VISION_MODEL_NOT_READY","LOCAL_VISION_MODEL_CHANGED",
             "LOCAL_VISION_INVALID_RESPONSE","LOCAL_VISION_REDIRECT_REJECTED","LOCAL_VISION_FAILED","LOCAL_VISION_TIMEOUT"}
    return code if code in allowed else "UNCLASSIFIED" if code else "none"


class MLCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(gt=0)
    comparability_confirmed: bool = False
    provider: Literal["aitunnel", "ollama"] | None = None
    model: str | None = None
    api_key: str | None = None


class DraftPhotoAdviceCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(gt=0)
    execution_id: UUID
    photo_id: UUID


PHOTO_REVIEW_TIMEOUT_SECONDS = 20.0


def version(v, kind, name, version_name, artifact=None):
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert
    cls = v.models["predictor_versions"]
    v.session.execute(insert(cls.__table__).values(kind=kind, name=name, version=version_name, artifact_ref=artifact)
        .on_conflict_do_nothing(index_elements=["kind", "name", "version"]))
    return v.session.scalar(select(cls).where(cls.kind == kind, cls.name == name, cls.version == version_name))


def operation_payload(order, rule, checklist):
    if not rule or not checklist:
        raise HTTPException(422, "MISSING_OPERATION: требуется правило и сохранённый чек-лист")
    origin = order.operation_snapshot.get("data_origin") or rule.data_origin
    kind = order.operation_snapshot.get("maintenance_type")
    if not kind:
        raise HTTPException(422, "MISSING_MAINTENANCE_TYPE")
    return dict(schema_version="maintenance-0.1", data_origin=origin,
        operation_id=str(rule.operation_template_id), operation_version_id=str(rule.maintenance_rule_id),
        version=rule.rule_version, code=order.operation_snapshot.get("code", rule.operation.code),
        title=order.operation_snapshot.get("title", rule.operation.title), maintenance_type=kind,
        instructions=rule.operation.description or rule.operation.title,
        crew_size=order.required_people_snapshot, raw_norm_value=str(order.norm_hours_snapshot),
        norm_unit={"total_person_hours": "person_hour"}.get(order.norm_hours_basis_snapshot, "unconfirmed"),
        planning_duration_minutes=None, duration_basis=None, qualification_ids=[],
        checklist=[dict(checklist_item_id=i["id"], text=i["text"], answer_kind=i["answerKind"], unit=i["unit"],
                        required=i["required"], visual_verifiability=i["visualVerifiability"], photo_required=i["photoRequired"])
                   for i in checklist], status="approved" if rule.publication_status == "published" else "draft",
        source_ref=rule.source_ref)


def build_snapshot(v, order):
    from .forecasting import task_snapshot
    snapshot, item, entry = task_snapshot(v, order)
    return snapshot, entry, item.rule.confirmed


def forecast_view(result):
    return dict(resultId=str(result.result_id), method=result.method, methodVersion=result.method_version,
                modelRef=result.model_ref, status=result.status, recommendedDate=str(result.recommended_date) if result.recommended_date else None,
                mandatoryDueDate=str(result.mandatory_due_date) if result.mandatory_due_date else None,
                overdue=result.overdue, uncertaintyKind=result.uncertainty.kind, uncertaintyNote=result.uncertainty.note,
                 explanation=result.explanation, warnings=result.warnings, errorCode=result.error_code, elapsedMs=result.elapsed_ms)


def read_review_photos(rows, photo_path, limits, origin, execution_id):
    if len(rows) > limits.photo_review_max_files or sum(p.file_size for p in rows) > limits.photo_review_max_bytes:
        raise HTTPException(413, "PHOTO_REVIEW_LIMIT_EXCEEDED")
    payload_photos = []
    total_bytes = 0
    blobs = {}
    for p in rows:
        path = photo_path(p)
        if not path.is_file():
            raise HTTPException(422, "Фотография отсутствует в хранилище")
        try:
            with path.open("rb") as stream:
                blob = stream.read(MAX_BYTES + 1)
        except OSError:
            raise HTTPException(503, "PHOTO_STORAGE_UNAVAILABLE") from None
        total_bytes += len(blob)
        if total_bytes > limits.photo_review_max_bytes:
            raise HTTPException(413, "PHOTO_REVIEW_LIMIT_EXCEEDED")
        try:
            mime, _, width, height = inspect_image(blob)
            if (len(blob) != p.file_size or hashlib.sha256(blob).hexdigest() != p.sha256.strip()
                    or mime != p.mime_type):
                raise ValueError("Stored evidence changed")
        except Exception:
            raise HTTPException(422, "PHOTO_CONTENT_INVALID") from None
        blobs[p.evidence_file_id] = blob
        payload_photos.append(dict(schema_version="maintenance-0.1", data_origin=origin,
            photo_id=str(p.evidence_file_id), execution_id=str(execution_id), equipment_id=str(p.equipment_id),
            checklist_item_id=str(p.checklist_item_id), phase=p.stage, view_key=p.view_key, mime_type=p.mime_type,
            file_size_bytes=p.file_size, width=width, height=height, original_sha256=p.sha256.strip(),
            captured_at=p.captured_at.isoformat() if p.captured_at else None, uploaded_at=p.uploaded_at.isoformat(),
            uploaded_by=str(p.uploaded_by), content_url=f"/api/v1/maintenance/photos/{p.evidence_file_id}/content"))
    return payload_photos, blobs


def register_ml_routes(app, views, photo_path, require_role, check_revision):
    # Imported lazily by create_app; the ML namespace never shadows backend app.
    from ml_service.app.cv.api import invoke_review
    from ml_service.app.core.config import settings as ml_settings

    @app.post("/api/v1/maintenance/tasks/{task_id}/forecast")
    def forecast(task_id: UUID, command: MLCommand, v=Depends(views)):
        from .forecasting import forecast_task
        require_role(v.principal, "dispatcher", "engineer")
        return forecast_task(v, task_id, command.expected_revision, app.state.forecaster,
                             timeout_seconds=app.state.settings.forecast_timeout_seconds)

    @app.get("/api/v1/maintenance/ai/models")
    def list_ai_models(v=Depends(views)):
        from ml_service.app.cv.local_vision import scan_local_ollama_models
        from ml_service.app.providers.aitunnel import AITunnelConfig, DEFAULT_MODEL

        ollama_ok, ollama_models, ollama_err = scan_local_ollama_models()
        local_provider = {
            "id": "ollama",
            "name": "Локальная Ollama (GPU/CPU)",
            "description": "Локальная служба Ollama (127.0.0.1:11434) для анализа фото без внешней сети.",
            "available": ollama_ok,
            "error": ollama_err,
            "models": ollama_models if ollama_ok else [],
        }
        from ml_service.app.providers.policy import is_local_only
        if is_local_only():
            return {
                "current_provider": "ollama",
                "providers": [
                    {
                        "id": "aitunnel",
                        "name": "Облачный AI Tunnel",
                        "description": "Отключён локальным режимом: данные не покидают контур.",
                        "available": False,
                        "has_server_key": False,
                        "error": "EXTERNAL_LLM_DISABLED",
                        "models": [],
                    },
                    local_provider,
                ],
            }
        server_aitunnel_key = bool(os.environ.get("AITUNNEL_API_KEY") or os.environ.get("AI_TUNNEL_API_KEY"))
        try:
            configured_vision_model = AITunnelConfig.from_environment("vision").model
        except ValueError:
            configured_vision_model = DEFAULT_MODEL

        aitunnel_models = [
            {
                "id": "qwen3.7-flash",
                "name": "Qwen3.7 Flash",
                "description": "Мультимодальная vision-модель по умолчанию для анализа фотографий",
            },
            {
                "id": "qwen3.8-flash",
                "name": "Qwen3.8 Flash",
                "description": "Обновлённая мультимодальная vision-модель для сложного визуального анализа",
            },
            {
                "id": "qwen4-max",
                "name": "Qwen4 Max",
                "description": "Флагманская мультимодальная модель высокой детализации",
            },
        ]
        if configured_vision_model and all(m["id"] != configured_vision_model for m in aitunnel_models):
            aitunnel_models.insert(
                0,
                {
                    "id": configured_vision_model,
                    "name": configured_vision_model,
                    "description": "Модель, заданная на сервере",
                },
            )

        server_gigachat = bool(os.environ.get("GIGACHAT_CREDENTIALS", "").strip())
        effective_provider = "gigachat" if (server_gigachat and not server_aitunnel_key and app.state.settings.photo_review_provider == "aitunnel") else app.state.settings.photo_review_provider
        gc_model = os.environ.get("GIGACHAT_MODEL", "GigaChat-2-Max").strip() or "GigaChat-2-Max"
        return {
            "current_provider": effective_provider,
            "providers": [
                *(
                    [{
                        "id": "gigachat",
                        "name": "GigaChat",
                        "description": "Мультимодальный анализ фотографий через GigaChat.",
                        "available": True,
                        "has_server_key": True,
                        "error": None,
                        "models": [{"id": gc_model, "name": gc_model, "description": "Подключённая модель GigaChat"}],
                    }]
                    if server_gigachat else []
                ),
                {
                    "id": "aitunnel",
                    "name": "Облачный AI Tunnel",
                    "description": "Облачный анализ фотографий с помощью мультимодальной vision-модели.",
                    "available": server_aitunnel_key,
                    "has_server_key": server_aitunnel_key,
                    "error": None if server_aitunnel_key else "AITUNNEL_NOT_CONFIGURED",
                    "models": aitunnel_models,
                },
                local_provider,
            ]
        }

    def analyze_photo_review(task_id,command,v,automatic=False):
        from ml_service.app.cv.api import invoke_review

        if not automatic: require_role(v.principal, "engineer")
        order = v.task(task_id, lock=True)
        check_revision(order, command.expected_revision)
        reports = v.rows("work_reports", work_order_id=task_id)
        report = max(reports, key=lambda r: r.revision_no) if reports else None
        if not report or report.status != "submitted" or order.status != "in_review":
            raise HTTPException(409, "Фотоанализ требует замороженную отправленную попытку")
        rule, _, _, _ = v.operation(order)
        op = operation_payload(order, rule, report.checklist_snapshot)
        rows = [p for p in v.rows("evidence_files", work_report_id=report.work_report_id)
                if p.stage in ("before", "after") and p.checklist_item_id and p.view_key and p.equipment_id]
        if not rows:
            raise HTTPException(422, "Недостаточно фото с привязками для анализа")
        if len({p.equipment_id for p in rows}) != 1:
            raise HTTPException(422, "Фотографии отчёта должны относиться к одной единице оборудования")
        limits = app.state.settings
        payload_photos, blobs = read_review_photos(rows, photo_path, limits, op["data_origin"], report.work_report_id)
        answers = {str(a.checklist_template_id): a.response_value.get("answer") for a in v.rows("checklist_results", work_report_id=report.work_report_id)}
        readings=[dict(parameter_code=r.parameter_code,phase=r.phase,value=str(r.numeric_value),unit=r.unit_code,measured_at=r.measured_at.isoformat()) for r in v.rows("work_readings",work_report_id=report.work_report_id)]
        from app.integration.ai_providers import resolve_photo_review_provider
        from ml_service.app.providers.policy import ExternalLLMDisabled, is_local_only
        try:
            selected_provider = resolve_photo_review_provider(limits.photo_review_provider, command.provider)
        except ExternalLLMDisabled:
            raise HTTPException(
                503,
                "EXTERNAL_LLM_DISABLED: локальный режим запрещает внешний фотоанализ.",
            ) from None
        if (not is_local_only() and selected_provider == "aitunnel"
                and not (os.environ.get("AITUNNEL_API_KEY") or os.environ.get("AI_TUNNEL_API_KEY") or command.api_key)
                and os.environ.get("GIGACHAT_CREDENTIALS", "").strip()):
            selected_provider = "gigachat"
        if selected_provider == "gigachat":
            from ml_service.app.cv.aitunnel import VISION_SYSTEM_PROMPT, LIMITATIONS
            from ml_service.app.cv.local_vision import LocalVisionClient, ProviderFailure, review_vision_photos
            from app.assistant.gigachat_provider import GigaChatAssistantClient, GigaChatConfig, GigaChatFailure

            gc_config = replace(GigaChatConfig.from_environment(), timeout=min(110, limits.photo_review_timeout_seconds))
            class _GigaChatVision(GigaChatAssistantClient):
                assess = LocalVisionClient.assess
                assess_single = LocalVisionClient.assess_single
                system_prompt = VISION_SYSTEM_PROMPT
                max_image_dim = 1024
                def check_model(self):
                    if not self.config.credentials:
                        raise ProviderFailure("GIGACHAT_NOT_CONFIGURED")
                def chat(self, messages, schema, tokens, *, tools=None):
                    try:
                        return super().chat(messages, schema, max(800, tokens), tools=tools)
                    except GigaChatFailure as exc:
                        raise ProviderFailure(str(exc), reason=exc.reason) from None

            prompt_version = "maintenance-gigachat-vision-v1"
            expected_model = gc_config.model_ref
            predictor_family = "gigachat"
            provider = lambda req, loader: review_vision_photos(
                req, loader, _GigaChatVision(gc_config),
                comparability_confirmed=lambda b, a: command.comparability_confirmed,
                limitations=LIMITATIONS,
                unavailable={"GIGACHAT_NOT_CONFIGURED", "GIGACHAT_AUTH_FAILED", "GIGACHAT_RATE_LIMITED", "GIGACHAT_UNAVAILABLE"},
                timeout_code="GIGACHAT_TIMEOUT",
            )
        elif selected_provider == "ollama":
            from ml_service.app.cv.local_vision import LocalVisionConfig, PROMPT_VERSION, review_local_photos
            try:
                if command.model:
                    vision_config = LocalVisionConfig.resolve_model(command.model)
                else:
                    vision_config = LocalVisionConfig.from_environment()
                vision_config = replace(vision_config, timeout=limits.photo_review_timeout_seconds)
            except ValueError:
                raise HTTPException(503, "LOCAL_VISION_CONFIGURATION_INVALID") from None
            except Exception as e:
                raise HTTPException(422, f"LOCAL_VISION_MODEL_NOT_READY: {e}") from None
            prompt_version = PROMPT_VERSION
            expected_model = vision_config.model_ref
            predictor_family = "ollama"
            provider = lambda req, loader: review_local_photos(req, loader, config=vision_config,
                comparability_confirmed=lambda b, a: command.comparability_confirmed)
        elif selected_provider == "aitunnel":
            from ml_service.app.cv.aitunnel import PROMPT_VERSION, review_cloud_photos
            from ml_service.app.providers.aitunnel import AITunnelConfig
            env = dict(os.environ)
            if command.api_key:
                env["AITUNNEL_API_KEY"] = command.api_key
            if command.model:
                env["AITUNNEL_VISION_MODEL"] = command.model
            try:
                cloud_config = replace(AITunnelConfig.from_environment("vision", environment=env),
                    timeout=min(110, limits.photo_review_timeout_seconds))
            except ValueError as ve:
                raise HTTPException(422, f"AITUNNEL_CONFIGURATION_INVALID: {ve}") from None
            prompt_version = PROMPT_VERSION
            expected_model = cloud_config.model_ref
            predictor_family = "aitunnel"
            provider = lambda req, loader: review_cloud_photos(req, loader, config=cloud_config,
                comparability_confirmed=lambda b, a: command.comparability_confirmed)
        else:
            raise HTTPException(422, "Недопустимый провайдер фотоанализа; выберите AI Tunnel или Ollama")
        request = dict(schema_version="maintenance-0.1", data_origin=op["data_origin"], execution_id=str(report.work_report_id),
            operation=op, photos=payload_photos, prompt_set_version=prompt_version, report=dict(
                schema_version="maintenance-0.1", data_origin=op["data_origin"], execution_id=str(report.work_report_id),
                task_id=str(task_id), attempt_number=report.revision_no, state="submitted", performed_at=report.execution_context.get("performed_at") or report.submitted_at.isoformat(),
                submitted_at=report.submitted_at.isoformat(), submitted_by=str(report.submitted_by), narrative=(report.comment or "Отчёт без комментария")+("\nПротокол исполнителя (не результат OCR): "+json.dumps(readings,ensure_ascii=False) if readings else ""),
                answers=[dict(checklist_item_id=i["id"], status="done" if answers.get(i["id"]) == "done" else "not_done",
                    value=answers.get(i["id"]), unit=i["unit"], comment=None, completed_at=report.submitted_at.isoformat()) for i in report.checklist_snapshot],
                photo_ids=[p["photo_id"] for p in payload_photos]))
        result = invoke_review(PhotoReviewRequest.model_validate_json(json.dumps(request)), blobs.__getitem__,
                               comparability_confirmed=lambda b, a: command.comparability_confirmed,
                               timeout_seconds=app.state.settings.photo_review_timeout_seconds,
                               provider=provider, expected_model_ref=expected_model)
        ui = dict(id=str(result.ai_review_id), executionId=str(result.execution_id), status=result.status,
            modelRef=result.model_ref, promptSetVersion=result.prompt_set_version, createdAt=result.created_at.isoformat(),
            elapsedMs=result.elapsed_ms,
            items=[dict(id=str(i.checklist_item_id), label=next(c["text"] for c in report.checklist_snapshot if c["id"] == str(i.checklist_item_id)),
                        verdict=i.verdict, note=i.observation,
                        beforePhotoId=str(i.before_photo_id) if i.before_photo_id else None,
                        afterPhotoId=str(i.after_photo_id) if i.after_photo_id else None,
                        assessment=i.visual_assessment.model_dump() if i.visual_assessment else None) for i in result.item_results],
            limitations=result.limitations, errorCode=result.error_code)
        from app.integration.photo_evidence import classify_evidence,compare_readings
        ui["classification"]=classify_evidence(result,manual_evidence_required=bool(order.operation_snapshot.get("required_acts")) or any(i["required"] and i["visualVerifiability"]!="visible" for i in report.checklist_snapshot))
        ui["readingComparison"]=compare_readings(readings,result)
        if any(r["status"]=="mismatch" for r in ui["readingComparison"]): ui["classification"]="manual_review"

        # Wire attempt binding and auxiliary assessment for Chief Engineer decision support
        from ml_service.app.cv.api import invoke_attempt_review, check_assessment_staleness
        before_row = next((p for p in rows if p.stage == "before"), None)
        after_row = next((p for p in rows if p.stage == "after"), None)
        before_blob = blobs.get(before_row.evidence_file_id) if before_row else None
        after_blob = blobs.get(after_row.evidence_file_id) if after_row else None
        vlm_first = result.item_results[0].visual_assessment.model_dump() if (result.item_results and result.item_results[0].visual_assessment) else None

        auxiliary_assessment = invoke_attempt_review(
            work_order_id=task_id,
            attempt_no=report.revision_no,
            equipment_type=str(order.operation_snapshot.get("equipment_type") or order.operation_snapshot.get("code") or "engineering_equipment"),
            before_photo_id=before_row.evidence_file_id if before_row else None,
            after_photo_id=after_row.evidence_file_id if after_row else None,
            before_blob=before_blob,
            after_blob=after_blob,
            comparability_confirmed=command.comparability_confirmed,
            model_ref=result.model_ref,
            vlm_assessment_dict=vlm_first,
        )
        auxiliary_assessment = auxiliary_assessment.with_staleness_check(before_blob, after_blob)
        ui["auxiliaryAssessment"] = auxiliary_assessment.model_dump(mode="json")

        predictor = version(v, "vision", predictor_family, result.model_ref or "unavailable", result.model_ref)
        v.repo.add("ai_quality_checks", ai_quality_check_id=result.ai_review_id, site_id=v.principal.site_id,
            work_order_id=task_id, work_report_id=report.work_report_id, predictor_version_id=predictor.predictor_version_id,
            status="failed" if result.status == "failed" else "ok" if result.status == "completed" else "inconclusive",
            assessment="inconclusive", findings={"canonical": json.loads(result.model_dump_json()), "ui": ui, "auxiliary_assessment": auxiliary_assessment.model_dump(mode="json")})
        v.session.commit()
        logger.info("ml_result tool=photo-review task=%s review=%s status=%s model=%s code=%s elapsed_ms=%s",
                    task_id, result.ai_review_id, result.status, result.model_ref or "none",
                    logged_error_code(result.error_code), result.elapsed_ms)
        return ui

    @app.post("/api/v1/maintenance/tasks/{task_id}/photo-review")
    def photo_review(task_id: UUID,command:MLCommand,v=Depends(views)):
        return analyze_photo_review(task_id,command,v)

    def draft_binding(v, request, task_id, command):
        require_role(v.principal, "executor")
        order = v.task(task_id, lock=True)
        current = authenticate(request, v.session, lock=True)
        if (current.user_id, current.site_id, current.role) != (v.principal.user_id, v.principal.site_id, v.principal.role):
            raise HTTPException(403, "Контекст доступа изменился")
        check_revision(order, command.expected_revision)
        report = max(v.rows("work_reports", work_order_id=task_id), key=lambda r: r.revision_no, default=None)
        if not report or order.status != "in_progress" or report.status != "draft" or report.work_report_id != command.execution_id:
            raise HTTPException(409, "Анализ доступен только для текущего черновика")
        if report.submitted_by != current.user_id:
            raise HTTPException(403, "Анализ доступен только автору черновика")
        photo = v.one("evidence_files", work_order_id=task_id, work_report_id=report.work_report_id,
                      evidence_file_id=command.photo_id)
        equipment_ids = {row.equipment_id for row in v.rows("work_order_equipment", work_order_id=task_id)}
        item = next((i for i in report.checklist_snapshot if i["id"] == str(photo.checklist_item_id)), None)
        if photo.stage not in ("before", "after") or not (photo.view_key or "").strip() or not item or photo.equipment_id not in equipment_ids:
            raise HTTPException(422, "У фотографии нет действующей привязки к пункту и оборудованию")
        return order, report, photo, item

    @app.post("/api/v1/maintenance/tasks/{task_id}/draft-photo-advice")
    def draft_photo_advice(task_id: UUID, command: DraftPhotoAdviceCommand, request: Request,
                           response: Response, v=Depends(views)):
        from ml_service.app.cv.local_vision import LocalVisionConfig, PROMPT_VERSION, review_local_photos

        order, report, photo, item = draft_binding(v, request, task_id, command)
        rule, _, _, _ = v.operation(order)
        op = operation_payload(order, rule, [item])
        op["instructions"] = order.operation_snapshot.get("instructions") or op["title"]
        limits = app.state.settings
        photos, blobs = read_review_photos([photo], photo_path, limits, op["data_origin"], report.work_report_id)
        snapshot = DraftPhotoReviewRequest.model_validate_json(json.dumps(dict(
            schema_version="maintenance-0.1", data_origin=op["data_origin"], execution_id=str(command.execution_id),
            operation=op, photos=photos, prompt_set_version=PROMPT_VERSION, report=dict(
                execution_id=str(command.execution_id), state="draft", submitted_at=None, photo_ids=[str(command.photo_id)]),
        )))
        # No ORM objects or report locks cross the inference boundary.
        v.session.rollback()
        try:
            config = replace(LocalVisionConfig.from_environment(), timeout=limits.photo_review_timeout_seconds)
        except ValueError:
            raise HTTPException(503, "LOCAL_VISION_CONFIGURATION_INVALID") from None
        result = invoke_review(snapshot, blobs.__getitem__, timeout_seconds=limits.photo_review_timeout_seconds,
                               provider=lambda req, loader: review_local_photos(req, loader, config=config),
                               expected_model_ref=config.model_ref)
        _, _, current_photo, _ = draft_binding(v, request, task_id, command)
        if (current_photo.sha256.strip() != snapshot.photos[0].original_sha256
                or current_photo.stage != snapshot.photos[0].phase
                or current_photo.view_key != snapshot.photos[0].view_key
                or current_photo.checklist_item_id != snapshot.photos[0].checklist_item_id
                or current_photo.equipment_id != snapshot.photos[0].equipment_id):
            raise HTTPException(409, "Фото изменилось во время анализа")
        if not photo_path(current_photo).is_file():
            raise HTTPException(422, "Фотография больше не доступна в хранилище")
        item_result = result.item_results[0] if len(result.item_results) == 1 else None
        if item_result and (
            (item_result.before_photo_id, item_result.after_photo_id) != (
                (command.photo_id, None) if current_photo.stage == "before" else (None, command.photo_id))
        ):
            raise HTTPException(502, "INVALID_RESPONSE")
        response.headers["Cache-Control"] = "private, no-store"
        return dict(scope="draft_advice", taskId=str(task_id), taskRevision=command.expected_revision,
                    executionId=str(command.execution_id), photoId=str(command.photo_id), status=result.status,
                    modelRef=result.model_ref, errorCode=result.error_code,
                    observation=item_result.observation if item_result else None,
                    limitations=["Подсказка по одному кадру. Не меняет комплектность и не подтверждает выполнение.",
                                 *result.limitations])

    @app.get("/api/v1/maintenance/rag/search")
    def rag_search(q: str, response: Response, limit: int = 5, equipment_class: str | None = None, requested_revision: str | None = None,
                   task_id: UUID | None = None, v=Depends(views)):
        q_str = q.strip()
        if not 1 <= len(q_str) <= 300:
            raise HTTPException(422, "Поисковый запрос должен содержать от 1 до 300 символов")
        limit = min(max(limit, 1), 20)
        if task_id is not None:
            from .task_instructions import CACHE, search_for_task
            response.headers.update(CACHE)
            return search_for_task(v, task_id, q_str, limit)
        from ml_service.app.rag import get_rag_service, RetrievalQuery
        from .instruction_rag import instruction_chunks
        session = getattr(v, "session", None)
        service = get_rag_service(session=session)
        query_obj = RetrievalQuery(
            query=q_str,
            site_id=str(v.principal.site_id),
            user_role=v.principal.role,
            equipment_class=equipment_class,
            requested_revision=requested_revision,
            top_k=limit,
        )
        response.headers["Cache-Control"] = "private, no-store"
        return service.query(query_obj, additional_chunks=instruction_chunks(v, query_obj)).model_dump(mode="json")

    def automatic_photo_review(task_id,revision,principal):
        from .projections import Views
        with app.state.factory() as session:
            v=Views(session,app.state.models,principal)
            report_id=None
            try:
                order=v.task(task_id,lock=True)
                reports=v.rows('work_reports',work_order_id=task_id)
                current=max(reports,key=lambda r:r.revision_no)
                if (order.status!='in_review' or order.revision!=revision or current.status!='submitted'
                        or current.submitted_by!=principal.user_id or v.rows("ai_quality_checks",work_report_id=current.work_report_id)):return
                report_id=current.work_report_id
                analyze_photo_review(task_id,MLCommand(expected_revision=revision,comparability_confirmed=False),v,automatic=True)
            except Exception as exc:
                session.rollback()
                logger.warning('automatic_photo_review_failed task=%s type=%s',task_id,type(exc).__name__)
                # Unexpected pre-inference errors are persisted as failures, never a fake successful analysis.
                try:
                    order=v.task(task_id,lock=True)
                    reports=v.rows('work_reports',work_order_id=task_id)
                    current=max(reports,key=lambda r:r.revision_no)
                    if (current.work_report_id!=report_id or current.submitted_by!=principal.user_id or order.status!='in_review'
                            or v.rows('ai_quality_checks',work_report_id=current.work_report_id)):return
                    from datetime import datetime,timezone
                    from uuid import uuid4
                    identity=uuid4()
                    ui=dict(id=str(identity),executionId=str(current.work_report_id),status='failed',modelRef=None,
                        promptSetVersion='automatic-photo-review-v2',createdAt=datetime.now(timezone.utc).isoformat(),
                        items=[],limitations=['Автоматический анализ не завершился. Повторите проверку вручную; работа не принята.'],errorCode='AUTO_PHOTO_REVIEW_FAILED',classification='manual_review')
                    predictor=version(v,'vision','automatic-photo-worker','failed-v2')
                    v.repo.add('ai_quality_checks',ai_quality_check_id=identity,site_id=order.site_id,work_order_id=task_id,
                        work_report_id=current.work_report_id,predictor_version_id=predictor.predictor_version_id,status='failed',assessment='inconclusive',findings={'ui':ui,'failure_code':'AUTO_PHOTO_REVIEW_FAILED'})
                    session.commit()
                except Exception:
                    session.rollback();logger.error('automatic_photo_failure_persistence_unavailable task=%s',task_id)
    app.state.automatic_photo_review=automatic_photo_review
