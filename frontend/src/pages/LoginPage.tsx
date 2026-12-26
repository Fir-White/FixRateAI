import { useContext, useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { DEMO_MODE } from "@/shared/api/request";
import { ROLE_DESCRIPTIONS, ROLE_LABELS, homePathForRole } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import type { Role } from "@/shared/types/domain";
import { Button } from "@/shared/ui/Button";
import { FormField, Input } from "@/shared/ui/Form";
import { Icon } from "@/shared/ui/Icon";
import { AuthPasswordInput } from "@/features/auth/AuthPasswordInput";
import { describeAuthFailure, focusAuthError, type AuthErrors } from "@/features/auth/authValidation";
import { useAuthValidation } from "@/features/auth/useAuthValidation";
import { AuthMotionContext } from "@/features/auth/AuthMotionContext";
import { AuthFormError } from "@/features/auth/AuthFormError";
import { AUTH_ENTRY_STATE } from "@/shared/motion/authEntry";

const ROLES: Role[] = ["dispatcher", "engineer", "executor", "admin"];

export function LoginPage() {
  const { profile, login, signIn, loading } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const motion = useContext(AuthMotionContext);
  const confirmedNavigation = useRef(false);
  const alive = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const formRef = useRef<HTMLFormElement>(null);
  const [serverFocus, setServerFocus] = useState<AuthErrors | null>(null);
  const validation = useAuthValidation("login", { email, password });
  useEffect(() => {
    if (!pending && serverFocus && formRef.current) {
      focusAuthError(formRef.current, serverFocus);
      setServerFocus(null);
    }
  }, [pending, serverFocus]);
  const navigate = useNavigate();
  const location = useLocation();
  const requested: unknown = location.state?.returnTo;
  const returnTo = typeof requested === 'string' && /^\/(?!\/)/.test(requested) && !/[\\\s]/.test(requested)
    ? requested : undefined;
  const active = !motion || /^\/login\/?$/.test(location.pathname);
  const activeRoute = useRef(active);
  activeRoute.current = active;
  const [setupRequired, setSetupRequired] = useState(false);
  useEffect(() => {
    if (DEMO_MODE || loading || profile || !active) return;
    const controller = new AbortController();
    fetch("/api/setup", {signal: controller.signal, cache: "no-store"})
      .then(async response => {
        if (!response.ok) return;
        const status = await response.json();
        if (!controller.signal.aborted) setSetupRequired(status.required === true);
      })
      .catch(() => { /* An unavailable setup status must not disable ordinary login. */ });
    return () => controller.abort();
  }, [active, loading, profile]);

  if (profile && !pending && !confirmedNavigation.current && active) return <Navigate to={returnTo ?? homePathForRole(profile.role)} replace />;
  if (setupRequired && active && !profile && !pending) return <Navigate to="/setup" replace />;

  return (
    <>
    <header className="auth-heading">
      {DEMO_MODE && <p className="auth-eyebrow">Демонстрационный вход</p>}
      <h1 id="login-title" tabIndex={-1}>{DEMO_MODE ? "Выберите роль" : "Вход в систему"}</h1>
      <p>{DEMO_MODE ? "Посмотрите, как устроено рабочее пространство каждой роли." : returnTo
        ? "Введите рабочую почту и пароль, чтобы вернуться в выбранный раздел."
        : "Введите рабочую почту и пароль"}</p>
    </header>

    {loading ? <p role="status" className="auth-session-loading">Загрузка сессии…</p> : DEMO_MODE ? (
      <div className="auth-demo">
        {ROLES.map(role => (
          <Button key={role} variant="secondary" className="auth-demo__role" onClick={() => {
            login(role);
            navigate(homePathForRole(role), { replace: true });
          }}>
            <span><strong>{ROLE_LABELS[role]}</strong><span>{ROLE_DESCRIPTIONS[role]}</span></span>
            <Icon name="chevron" size={17} />
          </Button>
        ))}
        <p className="auth-demo__note">Демонстрация на учебных данных. Выбранная роль действует только в этом режиме.</p>
      </div>
    ) : (
      <>
        <form ref={formRef} noValidate className="auth-form" aria-label="Вход в систему" aria-busy={pending} aria-describedby={error ? "login-error" : undefined} onSubmit={async event => {
          event.preventDefault();
          if (pending) return;
          setError("");
          if (!validation.validate(event.currentTarget)) return;
          setPending(true);
          try {
            const user = await signIn(email.trim(), password);
            if (!alive.current || !activeRoute.current) return;
            confirmedNavigation.current = true;
            const proceed = () => navigate(returnTo ?? homePathForRole(user.role), { replace: true, state: AUTH_ENTRY_STATE });
            if (motion) { if (!await motion.leaveAfterSuccess(proceed)) confirmedNavigation.current = false; }
            else proceed();
          } catch (failure) {
            const result = describeAuthFailure(failure, "login");
            setError(result.message ?? "");
            validation.server(result.fields);
            if (result.fields) setServerFocus(result.fields);
          } finally { if (alive.current) setPending(false); }
        }}>
          <fieldset disabled={pending}>
            <FormField label="Email" htmlFor="login-email" className="auth-field" error={validation.errors.email}>
              <Input id="login-email" name="email" className="auth-input" data-validation={validation.state("email")} type="email" required autoComplete="username" autoCapitalize="none" spellCheck={false} placeholder="name@company.ru" value={email} onBlur={event => validation.blur("email", event)} onChange={e => { setEmail(e.target.value); validation.change("email"); setError(""); }} />
            </FormField>
            <FormField label="Пароль" htmlFor="login-password" className="auth-field" error={validation.errors.password}>
              <AuthPasswordInput id="login-password" name="password" className="auth-input" data-validation={validation.state("password")} required autoComplete="current-password" placeholder="Введите пароль" value={password} onBlur={event => validation.blur("password", event)} onChange={e => { setPassword(e.target.value); validation.change("password"); setError(""); }} />
            </FormField>

            <AuthFormError id="login-error" message={error} />
            <Button className="auth-submit" type="submit" disabled={pending}>
              {pending ? <><span className="auth-spinner" aria-hidden="true" />Входим…</> : "Войти"}
            </Button>
          </fieldset>
        </form>
        <p className="auth-register">Новый сотрудник? <Link to="/register">Регистрация</Link></p>
      </>
    )}
    </>
  );
}
