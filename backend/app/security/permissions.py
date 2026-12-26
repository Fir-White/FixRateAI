"""Operational MVP/pilot rights; stored membership roles are never rewritten."""
import os

OPERATIONAL_PROFILES = frozenset(("mvp", "pilot"))
SITE_ACCESS_MANAGERS = ("admin", "chief_engineer")
ENGINEERING_ROLES = frozenset(("engineer", "chief_engineer"))
MVP_ENGINEERING = frozenset(("engineering_workspace", "order_table", "review_report", "edit_plan",
                             "edit_equipment", "edit_service", "prepare_catalog", "manage_instructions"))
GATES = {
    "create_system": ("chief_engineer","admin","dispatcher"),
    "engineering_workspace": ("chief_engineer",),
    "order_table": ("chief_engineer",),
    "review_report": ("chief_engineer",),
    "edit_plan": ("chief_engineer", "dispatcher", "admin"),
    "edit_equipment": ("chief_engineer", "admin"),
    "edit_service": ("chief_engineer", "admin"),
    "approve_service": ("chief_engineer",),
    "manage_instructions": ("chief_engineer",),
    "prepare_catalog": ("chief_engineer", "admin"),
    "edit_source_workbook": ("chief_engineer",),
    "confirm_task_instructions": ("chief_engineer",),
    "procurement_read": ("chief_engineer", "director"),
    "confirm_procurement": ("chief_engineer", "director"),
    "site_access": ("chief_engineer", "admin"),
    "approve_exception": ("chief_engineer",),
    "configure_ai_model": ("chief_engineer",),
}

TOOL_PERMISSIONS = {
    "ai_model_settings": "configure_ai_model",
    "ai_model_select": "configure_ai_model",
    "system_create": "create_system",
    "document_analysis_undo": "edit_source_workbook",
    "document_analysis_delete": "edit_source_workbook",
    "document_source_calendar": "edit_source_workbook",
    "document_clarifications": "edit_source_workbook",
    "document_clarification_resolve": "edit_source_workbook",
    "document_staffing": "edit_source_workbook",
    "training_plan_read": "edit_source_workbook",
    "training_plan_change": "edit_source_workbook",
    "training_plan_export": "edit_source_workbook",
    "procurement_reminder_read": "procurement_read",
    "component_reminder_read": "procurement_read",
    "procurement_reminder_save": "confirm_procurement",
    "component_reminder_save": "confirm_procurement",
    "procurement_read": "procurement_read",
    "procurement_history": "procurement_read",
    "procurement_line_save": "confirm_procurement",
    "annual_procurement_read": "procurement_read",
    **dict.fromkeys(("annual_procurement_supplier_create", "annual_procurement_item_create",
                     "annual_procurement_item_order", "annual_procurement_item_receive"), "confirm_procurement"),
    **dict.fromkeys(("order_table_read", "order_table_bindings", "order_table_preview",
                     "order_table_apply", "order_table_export"), "order_table"),
    "report_review": "review_report",
    **dict.fromkeys(("portfolio_save", "portfolio_monthly_assembly", "draft_policy_edit", "draft_place", "draft_undo_preview", "draft_undo",
                     "draft_save", "draft_split", "optimization_start", "optimization_apply", "optimization_cancel",
                       "publication_prepare", "planning_workspace_create", "planning_workspace_update", "planning_workspace_select_plan"), "edit_plan"),
    **dict.fromkeys(("equipment_create", "equipment_edit", "equipment_retire", "component_install",
                     "component_edit", "component_replace"), "edit_equipment"),
    **dict.fromkeys(("regulation_create", "regulation_edit"), "edit_service"),
    **dict.fromkeys(("instruction_create", "instruction_upload", "instruction_revise", "instruction_approve", "instruction_archive",
                     "instruction_generate"),
                    "manage_instructions"),
    **dict.fromkeys(("task_instruction_change_preview", "task_instruction_change_confirm",
                     "started_instruction_preview", "started_instruction_propose"), "confirm_task_instructions"),
    **dict.fromkeys(("catalog_import_preview", "catalog_import", "catalog_decision"), "prepare_catalog"),
    **dict.fromkeys(("users_list", "enrollment_read", "enrollment_create", "application_decide",
                     "staff_edit", "staff_create", "staff_account_edit", "staff_credentials_reset",
                     "equipment_type_create"), "site_access"),
    **dict.fromkeys(("workbook_upload", "workbook_from_catalog", "workbook_version_from_file", "workbook_catalog",
                     "document_analysis_create", "document_analysis_existing", "document_analysis_list", "document_analysis_read", "document_analysis_candidates", "document_candidate_matches", "document_candidate_confirm", "document_decision_read", "document_analysis_cancel", "document_analysis_retry",
                     "workbook_cells_save", "workbook_type", "workbook_from_registry", "workbook_delete",
                     "workbook_replacement_preview", "workbook_row_links", "workbook_row_links_preview",
                      "workbook_row_links_save", "workbook_norm_review", "workbook_norm_decide", "portfolio_workbook_evidence",
                      "planning_workspace_composition",
                     "workbook_issued_orders", "workbook_order_rows", "workbook_order_preview", "workbook_order_apply",
                     "instruction_xlsx_export", "workbook_instruction_preview", "workbook_instruction_apply",
                     "operation_xlsx_export", "workbook_operation_preview", "workbook_operation_apply"),
                    "edit_source_workbook"),
}


def permission_profile():
    profile = os.environ.get("FIXRATE_PERMISSION_PROFILE", "legacy")
    if profile not in ("legacy", "mvp", "pilot"):
        raise ValueError("FIXRATE_PERMISSION_PROFILE must be legacy, mvp or pilot")
    return profile


def is_operational_profile():
    return permission_profile() in OPERATIONAL_PROFILES


def director_has_chief_rights():
    return permission_profile() == "pilot"


def is_chief_equivalent(role):
    return role == "chief_engineer" or (role == "director" and director_has_chief_rights())


def chief_equivalent_roles():
    return ("chief_engineer", "director") if director_has_chief_rights() else ("chief_engineer",)


def site_access_manager_roles():
    return (*SITE_ACCESS_MANAGERS, "director") if director_has_chief_rights() else SITE_ACCESS_MANAGERS


def analysis_digest_role(role):
    """The pilot director is an equivalent workbook analyst, without rewriting the stored role."""
    return "chief_engineer" if role == "director" and director_has_chief_rights() else role


def _has_role(role, roles, *, exact=False, permission=None, profile=None):
    if permission == "create_system":
        return role in GATES[permission]
    """Keep compatibility by default; grant operational extras only by explicit gate."""
    if permission in ("edit_source_workbook", "confirm_task_instructions", "procurement_read", "confirm_procurement", "approve_service", "configure_ai_model", "site_access"):
        return role in GATES[permission]
    if (profile or permission_profile()) in OPERATIONAL_PROFILES and role in ENGINEERING_ROLES:
        if permission is not None:
            return permission in MVP_ENGINEERING
        role = "engineer"
    if exact:
        return role in roles
    hierarchy = {"chief_engineer": {"chief_engineer", "engineer", "dispatcher"},
                 "engineer": {"engineer", "dispatcher"}}
    return bool(hierarchy.get(role, {role}).intersection(roles))


def has_role(role, roles, *, exact=False, permission=None):
    profile = permission_profile()
    if _has_role(role, roles, exact=exact, permission=permission, profile=profile):
        return True
    if profile == "pilot" and role == "director":
        return _has_role("chief_engineer", roles, exact=exact, permission=permission, profile="mvp")
    return False


def permits(role, permission):
    return has_role(role, GATES[permission], exact=True, permission=permission)


def tool_allowed(role, tool):
    return has_role(role, tool.roles, exact=True, permission=TOOL_PERMISSIONS.get(tool.name))


def public_permissions(role):
    profile = permission_profile()
    if profile == "legacy":
        return {}
    return dict(permissionProfile=profile, permissions=[gate for gate in GATES if permits(role, gate)])
