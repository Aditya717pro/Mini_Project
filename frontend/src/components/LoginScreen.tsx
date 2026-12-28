import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { Activity, ArrowLeft, ArrowRight, Database, Eye, EyeOff, LockKeyhole, Mail, Smartphone, UserPlus } from 'lucide-react';
import { Alert, Button, Field } from '../components/ui';
import { AUTH_NOTICE_KEY } from '../lib/api';
import { PASSWORD_HINT, PASSWORD_MAX_LENGTH, passwordLengthError } from '../lib/password';
import type { PasswordResetChannel, PasswordResetRequestResult } from '../types';

interface RegisterPayload {
  email: string;
  password: string;
  fullName: string;
  phoneNumber?: string;
  bio?: string;
  organisation: string;
  title: string;
}

interface LoginScreenProps {
  apiBase: string;
  onLogin: (email: string, password: string) => Promise<void>;
  onRegister: (input: RegisterPayload) => Promise<void>;
  onRequestPasswordReset: (channel: PasswordResetChannel, identifier: string) => Promise<PasswordResetRequestResult>;
  onVerifyPasswordReset: (
    channel: PasswordResetChannel,
    identifier: string,
    otp: string,
    newPassword: string,
  ) => Promise<void>;
}

type AuthMode = 'login' | 'register' | 'forgot';

const AUTH_HASHES: Record<Exclude<AuthMode, 'login'>, string> = {
  register: '#register',
  forgot: '#forgot-password',
};

const modeFromLocation = (): AuthMode => {
  if (window.location.hash === AUTH_HASHES.register) return 'register';
  if (window.location.hash === AUTH_HASHES.forgot) return 'forgot';
  return 'login';
};

export const LoginScreen = ({
  apiBase,
  onLogin,
  onRegister,
  onRequestPasswordReset,
  onVerifyPasswordReset,
}: LoginScreenProps) => {
  const navigate = useNavigate();
  const [mode, setMode] = useState<AuthMode>(() => (typeof window === 'undefined' ? 'login' : modeFromLocation()));
  const authEntryActive = useRef(
    typeof window !== 'undefined' && Boolean(window.history.state?.meddatahubAuthMode),
  );
  const [loginForm, setLoginForm] = useState({ email: '', password: '' });
  const [showLoginPassword, setShowLoginPassword] = useState(false);
  const [registerForm, setRegisterForm] = useState({
    fullName: '',
    email: '',
    phoneNumber: '',
    city: '',
    bio: '',
    organisation: '',
    title: '',
    password: '',
    confirm: '',
  });
  const [resetForm, setResetForm] = useState({
    channel: 'email' as PasswordResetChannel,
    email: '',
    phoneNumber: '',
    otp: '',
    newPassword: '',
    confirm: '',
  });
  const [resetStep, setResetStep] = useState<'request' | 'verify' | 'link-sent'>('request');
  const [notice, setNotice] = useState('');
  const [previewCode, setPreviewCode] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const syncFromHistory = () => {
      const next = modeFromLocation();
      authEntryActive.current = next !== 'login';
      setMode(next);
      setError('');
      setNotice('');
      setPreviewCode(null);
      setPreviewUrl(null);
      if (next !== 'forgot') setResetStep('request');
    };
    window.addEventListener('popstate', syncFromHistory);
    return () => window.removeEventListener('popstate', syncFromHistory);
  }, []);

  useEffect(() => {
    const savedNotice = window.sessionStorage.getItem(AUTH_NOTICE_KEY);
    if (savedNotice) {
      setNotice(savedNotice);
      window.sessionStorage.removeItem(AUTH_NOTICE_KEY);
    }
  }, []);

  useEffect(() => {
    if (!notice || resetStep === 'verify' || resetStep === 'link-sent') return;
    const timer = window.setTimeout(() => setNotice(''), 5000);
    return () => window.clearTimeout(timer);
  }, [notice, resetStep]);

  const clearAuthHash = () => {
    if (window.location.hash) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
    }
  };

  const updateHistory = (next: AuthMode) => {
    if (next === 'login') {
      if (authEntryActive.current) {
        authEntryActive.current = false;
        window.history.back();
      } else {
        clearAuthHash();
      }
      return;
    }
    window.history.pushState({ meddatahubAuthMode: next }, '', AUTH_HASHES[next]);
    authEntryActive.current = true;
  };

  const describeError = (caught: unknown, fallback: string) =>
    caught instanceof Error && caught.message.toLowerCase().includes('failed to fetch')
      ? `Cannot reach backend API at ${apiBase}. Please ensure the FastAPI server is running (e.g. run "npm run dev" or "npm run dev:backend").`
      : caught instanceof Error
        ? caught.message
        : fallback;

  const storeCredential = (email: string, password: string, name?: string) => {
    if (typeof window !== 'undefined' && 'PasswordCredential' in window && navigator.credentials?.store) {
      try {
        const CredentialConstructor = (window as unknown as { PasswordCredential: new (init: Record<string, unknown>) => unknown }).PasswordCredential;
        const cred = new CredentialConstructor({ id: email, password, name });
        void navigator.credentials.store(cred as Credential);
      } catch {
        // Ignore
      }
    }
  };

  const submitLogin = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    setBusy(true);
    try {
      const email = loginForm.email.trim();
      const password = loginForm.password;
      await onLogin(email, password);
      clearAuthHash();
      storeCredential(email, password);
      navigate('/', { replace: true });
    } catch (caught) {
      setError(describeError(caught, 'Sign in failed.'));
    } finally {
      setBusy(false);
    }
  };

  const submitRegister = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    if (registerForm.password !== registerForm.confirm) {
      setError('Passwords do not match.');
      return;
    }
    const lengthError = passwordLengthError(registerForm.password);
    if (lengthError) {
      setError(lengthError);
      return;
    }
    setBusy(true);
    try {
      const email = registerForm.email.trim();
      const password = registerForm.password;
      const fullName = registerForm.fullName.trim();
      await onRegister({
        email,
        password,
        fullName,
        phoneNumber: registerForm.phoneNumber.trim(),
        bio: registerForm.bio.trim(),
        organisation: registerForm.organisation.trim() || 'Independent',
        title: registerForm.title.trim() || 'Researcher',
      });
      localStorage.setItem('app_profile_location', registerForm.city.trim());
      clearAuthHash();
      storeCredential(email, password, fullName);
      navigate('/', { replace: true });
    } catch (caught) {
      setError(describeError(caught, 'Registration failed.'));
    } finally {
      setBusy(false);
    }
  };

  const submitResetRequest = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    setBusy(true);
    try {
      const identifier =
        resetForm.channel === 'email' ? resetForm.email.trim() : resetForm.phoneNumber.trim();
      const result = await onRequestPasswordReset(resetForm.channel, identifier);
      setResetStep(resetForm.channel === 'sms' ? 'verify' : 'link-sent');
      setNotice(result.message);
      setPreviewCode(result.previewCode ?? null);
      setPreviewUrl(result.previewUrl ?? null);
    } catch (caught) {
      setError(describeError(caught, 'Could not request a password reset.'));
    } finally {
      setBusy(false);
    }
  };

  const submitResetVerify = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    const lengthError = passwordLengthError(resetForm.newPassword);
    if (lengthError) {
      setError(lengthError);
      return;
    }
    if (resetForm.newPassword !== resetForm.confirm) {
      setError('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const identifier =
        resetForm.channel === 'email' ? resetForm.email.trim() : resetForm.phoneNumber.trim();
      await onVerifyPasswordReset(resetForm.channel, identifier, resetForm.otp.trim(), resetForm.newPassword);
      if (resetForm.channel === 'email') {
        storeCredential(identifier, resetForm.newPassword);
        setLoginForm((prev) => ({ ...prev, email: identifier, password: '' }));
      }
      setResetForm((prev) => ({ ...prev, otp: '', newPassword: '', confirm: '' }));
      setPreviewCode(null);
      setPreviewUrl(null);
      switchMode('login');
      setNotice('Password updated. Sign in with your new password.');
    } catch (caught) {
      setError(describeError(caught, 'Could not reset the password.'));
    } finally {
      setBusy(false);
    }
  };

  const switchMode = (next: AuthMode) => {
    if (next === mode) return;
    updateHistory(next);
    setMode(next);
    setError('');
    setNotice('');
    setPreviewCode(null);
    setPreviewUrl(null);
    if (next === 'register') {
      setRegisterForm({
        fullName: '',
        email: '',
        phoneNumber: '',
        city: '',
        bio: '',
        organisation: '',
        title: '',
        password: '',
        confirm: '',
      });
    }
    if (next === 'forgot') {
      setResetForm((prev) => ({ ...prev, email: prev.email || loginForm.email.trim() }));
      setResetStep('request');
    }
  };

  const heading =
    mode === 'login'
      ? 'Sign in to the repository'
      : mode === 'register'
        ? 'Create a contributor account'
        : 'Reset your password';
  const description =
    mode === 'login'
      ? 'Use a seeded or registered account. Access tokens are issued by the FastAPI backend.'
      : mode === 'register'
        ? 'New self-service accounts are created with the Contributor role. An administrator can change roles later.'
        : resetForm.channel === 'sms'
          ? 'Enter your registered mobile number to receive a one-time code by SMS, then choose a new password.'
          : 'Enter your account email to receive a secure reset link, then choose a new password.';

  return (
    <div className="auth-shell">
      <div className="auth-panel">
        <div className="auth-brand">
          <div className="brand-mark"><Activity size={22} /></div>
          <div>
            <div className="brand-name">MedDataHub</div>
            <div className="brand-sub">Research Data Platform</div>
          </div>
        </div>

        <div className="auth-heading">
          <span className="auth-icon"><Database size={22} /></span>
          <h1>{heading}</h1>
          <p>{description}</p>
        </div>

        {error ? <Alert tone="danger" title="Authentication error">{error}</Alert> : null}
        {notice ? <Alert tone="info" title="Password reset">{notice}</Alert> : null}

        {mode === 'login' ? (
          <form key="login-form" className="auth-form" onSubmit={submitLogin} autoComplete="on">
            <Field label="Email" htmlFor="login-email">
              <input
                id="login-email"
                name="username"
                className="input"
                type="email"
                autoComplete="username"
                required
                value={loginForm.email}
                onChange={(event) => setLoginForm((prev) => ({ ...prev, email: event.target.value }))}
              />
            </Field>
            <Field label="Password" htmlFor="login-password">
              <div className="password-input-wrap">
                <input
                  id="login-password"
                  name="password"
                  className="input"
                  type={showLoginPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  required
                  value={loginForm.password}
                  onChange={(event) => setLoginForm((prev) => ({ ...prev, password: event.target.value }))}
                />
                <button
                  type="button"
                  className="password-toggle"
                  onClick={() => setShowLoginPassword((value) => !value)}
                  aria-label={showLoginPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showLoginPassword}
                  title={showLoginPassword ? 'Hide password' : 'Show password'}
                >
                  {showLoginPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </Field>
            <Button type="submit" disabled={busy} icon={<LockKeyhole size={16} />}>
              {busy ? 'Signing in...' : 'Sign in'}
            </Button>
            <button
              type="button"
              className="button-link inline-link forgot-password-link"
              onClick={() => switchMode('forgot')}
              data-testid="forgot-password-link"
            >
              <Mail size={14} />
              Forgot password? Reset with your email
            </button>
          </form>
        ) : mode === 'register' ? (
          <form key="register-form" className="auth-form" onSubmit={submitRegister} autoComplete="off">
            <div style={{ display: 'none', position: 'absolute', opacity: 0, pointerEvents: 'none' }} aria-hidden="true">
              <input type="text" name="fake_username_prevent_autofill" tabIndex={-1} autoComplete="off" />
              <input type="password" name="fake_password_prevent_autofill" tabIndex={-1} autoComplete="off" />
            </div>

            <Field label="Full name" htmlFor="register-name">
              <input
                id="register-name"
                name="signup_fullname"
                className="input"
                autoComplete="off"
                required
                value={registerForm.fullName}
                onChange={(event) => setRegisterForm((prev) => ({ ...prev, fullName: event.target.value }))}
              />
            </Field>
            <Field label="Email" htmlFor="register-email">
              <input
                id="register-email"
                name="signup_email"
                className="input"
                type="email"
                autoComplete="off"
                required
                value={registerForm.email}
                onChange={(event) => setRegisterForm((prev) => ({ ...prev, email: event.target.value }))}
              />
            </Field>
            <Field
              label="Phone number (optional)"
              hint="E.164 format, for example +15551234567."
              htmlFor="register-phone"
            >
              <input
                id="register-phone"
                name="signup_phone"
                className="input"
                type="tel"
                autoComplete="tel"
                value={registerForm.phoneNumber}
                onChange={(event) => setRegisterForm((prev) => ({ ...prev, phoneNumber: event.target.value }))}
              />
            </Field>
            <Field label="City" htmlFor="register-city">
              <input
                id="register-city"
                name="signup_city"
                className="input"
                autoComplete="address-level2"
                value={registerForm.city}
                onChange={(event) => setRegisterForm((prev) => ({ ...prev, city: event.target.value }))}
              />
            </Field>
            <Field label="Public bio" htmlFor="register-bio">
              <textarea
                id="register-bio"
                name="signup_bio"
                className="textarea"
                rows={2}
                value={registerForm.bio}
                onChange={(event) => setRegisterForm((prev) => ({ ...prev, bio: event.target.value }))}
              />
            </Field>
            <div className="form-grid">
              <Field label="Organisation" htmlFor="register-org">
                <input
                  id="register-org"
                  name="signup_organisation"
                  className="input"
                  autoComplete="off"
                  value={registerForm.organisation}
                  onChange={(event) => setRegisterForm((prev) => ({ ...prev, organisation: event.target.value }))}
                />
              </Field>
              <Field label="Job title" htmlFor="register-title">
                <input
                  id="register-title"
                  name="signup_title"
                  className="input"
                  autoComplete="off"
                  value={registerForm.title}
                  onChange={(event) => setRegisterForm((prev) => ({ ...prev, title: event.target.value }))}
                />
              </Field>
            </div>
            <div className="form-grid">
              <Field label="Password" hint={PASSWORD_HINT} htmlFor="register-password">
                <input
                  id="register-password"
                  name="signup_password"
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  maxLength={PASSWORD_MAX_LENGTH}
                  required
                  value={registerForm.password}
                  onChange={(event) => setRegisterForm((prev) => ({ ...prev, password: event.target.value }))}
                />
              </Field>
              <Field label="Confirm password" htmlFor="register-confirm">
                <input
                  id="register-confirm"
                  name="signup_confirm_password"
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  maxLength={PASSWORD_MAX_LENGTH}
                  required
                  value={registerForm.confirm}
                  onChange={(event) => setRegisterForm((prev) => ({ ...prev, confirm: event.target.value }))}
                />
              </Field>
            </div>
            <Button type="submit" disabled={busy} icon={<UserPlus size={16} />}>
              {busy ? 'Creating account...' : 'Create account'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              icon={<ArrowLeft size={16} />}
              onClick={() => switchMode('login')}
              data-testid="register-back-button"
              title="Back to sign in"
              aria-label="Back to sign in"
            />
          </form>
        ) : resetStep === 'request' ? (
          <form key="reset-request-form" className="auth-form" onSubmit={submitResetRequest} autoComplete="on">
            <Field label="Reset via">
              <div className="form-grid">
                <Button
                  type="button"
                  variant={resetForm.channel === 'email' ? 'primary' : 'secondary'}
                  size="sm"
                  icon={<Mail size={16} />}
                  onClick={() => setResetForm((prev) => ({ ...prev, channel: 'email' }))}
                >
                  Email
                </Button>
                <Button
                  type="button"
                  variant={resetForm.channel === 'sms' ? 'primary' : 'secondary'}
                  size="sm"
                  icon={<Smartphone size={16} />}
                  onClick={() => setResetForm((prev) => ({ ...prev, channel: 'sms' }))}
                >
                  SMS
                </Button>
              </div>
            </Field>
            {resetForm.channel === 'email' ? (
              <Field label="Account email" htmlFor="reset-email">
                <input
                  id="reset-email"
                  name="username"
                  className="input"
                  type="email"
                  autoComplete="username"
                  required
                  value={resetForm.email}
                  onChange={(event) => setResetForm((prev) => ({ ...prev, email: event.target.value }))}
                />
              </Field>
            ) : (
              <Field
                label="Registered mobile number"
                hint="E.164 format, for example +15551234567."
                htmlFor="reset-phone"
              >
                <input
                  id="reset-phone"
                  name="phone"
                  className="input"
                  type="tel"
                  autoComplete="tel"
                  required
                  value={resetForm.phoneNumber}
                  onChange={(event) => setResetForm((prev) => ({ ...prev, phoneNumber: event.target.value }))}
                />
              </Field>
            )}
            <Button
              type="submit"
              disabled={busy}
              icon={resetForm.channel === 'sms' ? <Smartphone size={16} /> : <Mail size={16} />}
            >
              {busy
                ? 'Sending request...'
                : resetForm.channel === 'sms'
                  ? 'Send reset code'
                  : 'Send reset link'}
            </Button>
          </form>
        ) : resetStep === 'link-sent' ? (
          <div className="auth-form">
            <Alert tone="info" title="Check your email">
              If an account exists for that address, a secure reset link is on its way. The link expires in 15
              minutes and can only be used once.
            </Alert>
            {previewUrl ? (
              <Alert tone="warning" title="Development preview link">
                No email provider is configured locally, so no message was sent. Use this link for local testing:
                {' '}
                <a className="button-link inline-link" href={previewUrl}>
                  Open reset link
                </a>
              </Alert>
            ) : null}
            <Button
              type="button"
              variant="secondary"
              icon={<ArrowLeft size={16} />}
              data-testid="reset-back-button"
              title="Back — use a different email"
              aria-label="Back — use a different email"
              onClick={() => {
                setResetStep('request');
                setError('');
                setNotice('');
                setPreviewCode(null);
                setPreviewUrl(null);
              }}
            />
          </div>
        ) : (
          <form key="reset-verify-form" className="auth-form" onSubmit={submitResetVerify} autoComplete="off">
            {previewCode ? (
              <Alert tone="warning" title="Development preview code">
                No {resetForm.channel === 'sms' ? 'SMS' : 'email'} provider is configured locally, so no message was
                sent. Use code <strong>{previewCode}</strong> for local testing.
              </Alert>
            ) : null}
            <Field
              label={resetForm.channel === 'sms' ? 'Registered mobile number' : 'Account email'}
              htmlFor="reset-verify-identifier"
            >
              <input
                id="reset-verify-identifier"
                className="input"
                type="text"
                readOnly
                value={
                  resetForm.channel === 'sms' ? resetForm.phoneNumber.trim() : resetForm.email.trim()
                }
              />
            </Field>
            <Field
              label="Six-digit code"
              hint={
                resetForm.channel === 'sms'
                  ? 'Check your SMS messages for the one-time code.'
                  : 'Check your inbox for the one-time code.'
              }
              htmlFor="reset-otp"
            >
              <input
                id="reset-otp"
                className="input"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                pattern="\d{6}"
                required
                value={resetForm.otp}
                onChange={(event) => setResetForm((prev) => ({ ...prev, otp: event.target.value }))}
              />
            </Field>
            <Field label="New password" hint={PASSWORD_HINT} htmlFor="reset-password">
              <input
                id="reset-password"
                className="input"
                type="password"
                autoComplete="new-password"
                maxLength={PASSWORD_MAX_LENGTH}
                required
                value={resetForm.newPassword}
                onChange={(event) => setResetForm((prev) => ({ ...prev, newPassword: event.target.value }))}
              />
            </Field>
            <Field label="Confirm new password" htmlFor="reset-confirm">
              <input
                id="reset-confirm"
                className="input"
                type="password"
                autoComplete="new-password"
                maxLength={PASSWORD_MAX_LENGTH}
                required
                value={resetForm.confirm}
                onChange={(event) => setResetForm((prev) => ({ ...prev, confirm: event.target.value }))}
              />
            </Field>
            <Button type="submit" disabled={busy} icon={<LockKeyhole size={16} />}>
              {busy ? 'Resetting password...' : 'Reset password'}
            </Button>
            <Button
              type="button"
              variant="secondary"
              icon={<ArrowLeft size={16} />}
              data-testid="reset-back-button"
              title={resetForm.channel === 'sms' ? 'Back — use a different phone number' : 'Back — use a different email'}
              aria-label={resetForm.channel === 'sms' ? 'Back — use a different phone number' : 'Back — use a different email'}
              onClick={() => {
                setResetStep('request');
                setError('');
                setNotice('');
                setPreviewCode(null);
                setPreviewUrl(null);
              }}
            />
          </form>
        )}

        {mode === 'forgot' ? (
          <button
            type="button"
            className="icon-btn"
            onClick={() => switchMode('login')}
            data-testid="auth-back-to-signin"
            title="Back to sign in"
            aria-label="Back to sign in"
          >
            <ArrowLeft size={16} />
          </button>
        ) : (
          <button
            className="auth-switch button-link inline-link"
            onClick={() => switchMode(mode === 'login' ? 'register' : 'login')}
          >
            {mode === 'login' ? 'Need an account? Register as a contributor' : 'Already registered? Sign in'}
            <ArrowRight size={14} />
          </button>
        )}
      </div>
    </div>
  );
};
