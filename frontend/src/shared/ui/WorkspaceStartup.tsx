import { AccessBrand } from "./Brand";
import "./workspace-startup.css";

export function WorkspaceStartup() {
  return <div className="auth-pending fr-startup" role="status" aria-label="Запуск FixRate AI">
    <div className="fr-startup-lockup">
      <AccessBrand />
      <span className="fr-startup-meter" aria-hidden="true"/>
    </div>
  </div>;
}
