import { useState, type FormEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Activity, ArrowLeft, Eye, EyeOff, LockKeyhole } from 'lucide-react';
import { Alert, Button, Field } from '../components/ui';
import { api, ApiError, AUTH_NOTICE_KEY } from '../lib/api';
import { PASSWORD_HINT, PASSWORD_MAX_LENGTH, passwordLengthError } from '../lib/password';

export const ResetPassword = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const token = searchParams.get('token')?.trim() ?? '';
  const [newPassword, setNewPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [revealed, setRevealed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    const lengthError = passwordLengthError(newPassword);
    if (lengthError) {
      setError(lengthError);
      return;
    }
    if (newPassword !== confirm) {
      setError('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      await api.resetPassword(token, newPassword);
      window.sessionStorage.setItem(
        AUTH_NOTICE_KEY,
        'Password updated. Sign in with your new password.',
      );
      navigate('/', { replace: true });
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 400) {
        setError('This reset link is invalid or has expired. Request a new one.');
      } else {
        setError(caught instanceof Error ? caught.message : 'Could not reset the password.');
      }
    } finally {
      setBusy(false);
    }
  };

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
          <span className="auth-icon"><LockKeyhole size={22} /></span>
          <h1>Choose a new password</h1>
          <p>Use {PASSWORD_MAX_LENGTH} characters or fewer. Your reset link can only be used once.</p>
        </div>

        {error ? <Alert tone="danger" title="Password reset error">{error}</Alert> : null}
        {!token ? (
          <Alert tone="warning" title="Missing reset token">
            This link is incomplete. Request a new password reset email.
          </Alert>
        ) : null}

        <form className="auth-form" onSubmit={submit} autoComplete="on">
          <Field label="New password" hint={PASSWORD_HINT} htmlFor="new-password">
            <div className="password-input-wrap">
              <input
                id="new-password"
                className="input"
                type={revealed ? 'text' : 'password'}
                autoComplete="new-password"
                required
                maxLength={PASSWORD_MAX_LENGTH}
                minLength={1}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
              />
              <button
                type="button"
                className="password-toggle"
                aria-label={revealed ? 'Hide password' : 'Show password'}
                onClick={() => setRevealed((current) => !current)}
              >
                {revealed ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </Field>
          <Field label="Confirm new password" htmlFor="confirm-password">
            <input
              id="confirm-password"
              className="input"
              type={revealed ? 'text' : 'password'}
              autoComplete="new-password"
              required
              maxLength={PASSWORD_MAX_LENGTH}
              minLength={1}
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
            />
          </Field>
          <Button type="submit" disabled={busy || !token} icon={<LockKeyhole size={16} />}>
            {busy ? 'Updating password...' : 'Update password'}
          </Button>
          <button
            type="button"
            className="icon-btn"
            data-testid="reset-password-back"
            title="Back — request a new link"
            aria-label="Back — request a new link"
            onClick={() => navigate('/#forgot-password')}
          >
            <ArrowLeft size={16} />
          </button>
        </form>
      </div>
    </div>
  );
};
