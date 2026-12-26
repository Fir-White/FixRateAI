-- Extend receipt commands without changing existing snapshots or selected plans.
BEGIN;
ALTER TABLE planning_workspace_commands
    DROP CONSTRAINT planning_workspace_commands_operation_check,
    ADD CONSTRAINT planning_workspace_commands_operation_check
        CHECK (operation IN ('create','update','select_plan'));
COMMIT;
