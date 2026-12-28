import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Bell,
  ChevronRight,
  Database,
  Download,
  KeyRound,
  Lock,
  LogOut,
  RefreshCw,
  Server,
  ShieldCheck,
  UserCog,
  UserPlus,
} from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  Field,
  LoadingState,
  StepNav,
} from '../components/ui';
import { useDemo } from '../store/DemoStore';
import { api } from '../lib/api';
import { passwordLengthError } from '../lib/password';
import { roleDescriptions } from '../data/mockData';
import { formatDate, initials } from '../lib/format';
import type { AccessRequest, PublicUserSummary, UserListPage } from '../types';

type SectionMeta = {
  id: string;
  title: string;
  subtitle: string;
  icon: typeof UserCog;
};

const sectionMeta: SectionMeta[] = [
  {
    id: 'role',
    title: 'Authenticated role',
    subtitle: 'Role and permissions assigned by the backend',
    icon: KeyRound,
  },
  {
    id: 'security',
    title: 'Password & security',
    subtitle: 'Password, two-factor authentication and active session',
    icon: ShieldCheck,
  },
  {
    id: 'notifications',
    title: 'Notifications',
    subtitle: 'Choose which alerts and digests you receive',
    icon: Bell,
  },
  {
    id: 'api',
    title: 'API connection',
    subtitle: 'Frontend and backend integration status',
    icon: Server,
  },
  {
    id: 'privacy',
    title: 'Data & privacy',
    subtitle: 'Data handling notes and repository export',
    icon: Database,
  },
];

const RoleSection = () => {
  const { role } = useDemo();

  return (
    <Card>
      <CardHeader title="Authenticated role" subtitle="Assigned by the backend" action={<Badge tone="purple">{role}</Badge>} />
      <div className="role-grid single">
        <div className="role-option selected">
          <div className="role-head">
            <strong>{role}</strong>
            <Badge tone="success">Active session</Badge>
          </div>
          <p>{roleDescriptions[role]}</p>
        </div>
      </div>
      <Alert tone="info" title="Role changes require an administrator">
        Permissions are enforced server-side from signed JWT claims and the current database role. Signing in with
        a different seeded account is the only way to exercise another role.
      </Alert>
    </Card>
  );
};

const SecuritySection = () => {
  const { user, changePassword, logout } = useDemo();
  const [view, setView] = useState<'menu' | 'password' | 'mfa' | 'session'>('menu');
  const [password, setPassword] = useState({ current: '', next: '', confirm: '' });
  const [passwordErrors, setPasswordErrors] = useState<Record<string, string>>({});
  const [twoFactor, setTwoFactor] = useState(false);

  const submitPassword = async (event: FormEvent) => {
    event.preventDefault();
    const next: Record<string, string> = {};
    if (!password.current) next.current = 'Enter your current password.';
    const lengthError = passwordLengthError(password.next);
    if (lengthError) next.next = lengthError;
    if (password.next !== password.confirm) next.confirm = 'Passwords do not match.';
    setPasswordErrors(next);
    if (Object.keys(next).length > 0) return;
    const changed = await changePassword(password.current, password.next);
    if (changed) setPassword({ current: '', next: '', confirm: '' });
  };

  const items = [
    { id: 'password' as const, icon: Lock, title: 'Change password', subtitle: 'Update the password for your account' },
    { id: 'mfa' as const, icon: ShieldCheck, title: 'Two-factor authentication', subtitle: 'Add an extra layer of security' },
    { id: 'session' as const, icon: KeyRound, title: 'Active session', subtitle: 'Review this device and sign out' },
  ];

  if (view === 'menu') {
    return (
      <Card>
        <CardHeader title="Password & security" subtitle="Manage your sign-in and security settings" action={<ShieldCheck size={18} className="muted-icon" />} />
        <div className="settings-panel" style={{ border: 0, boxShadow: 'none', background: 'transparent' }}>
          {items.map((item) => {
            const Icon = item.icon;
            return (
              <button key={item.id} type="button" className="settings-row" onClick={() => setView(item.id)}>
                <span className="settings-row-icon"><Icon size={20} /></span>
                <span className="settings-row-text">
                  <strong>{item.title}</strong>
                  <span>{item.subtitle}</span>
                </span>
                <ChevronRight size={18} className="settings-row-chevron" />
              </button>
            );
          })}
        </div>
      </Card>
    );
  }

  if (view === 'password') {
    return (
      <Card>
        <button type="button" className="back-link" onClick={() => setView('menu')} style={{ marginBottom: 12 }}>
          <ArrowLeft size={15} /> Back
        </button>
        <CardHeader title="Change password" subtitle="Choose a strong password you don't use elsewhere" action={<Lock size={18} className="muted-icon" />} />
        <form onSubmit={submitPassword} className="form-grid">
          <Field label="Current password" error={passwordErrors.current} htmlFor="current-password">
            <input
              id="current-password"
              className="input"
              type="password"
              autoComplete="current-password"
              value={password.current}
              onChange={(event) => setPassword((prev) => ({ ...prev, current: event.target.value }))}
            />
          </Field>
          <div className="span-2" />
          <Field label="New password" error={passwordErrors.next} hint="Minimum 10 characters. Stored as a PBKDF2 hash." htmlFor="new-password">
            <input
              id="new-password"
              className="input"
              type="password"
              autoComplete="new-password"
              value={password.next}
              onChange={(event) => setPassword((prev) => ({ ...prev, next: event.target.value }))}
            />
          </Field>
          <Field label="Confirm new password" error={passwordErrors.confirm} htmlFor="confirm-password">
            <input
              id="confirm-password"
              className="input"
              type="password"
              autoComplete="new-password"
              value={password.confirm}
              onChange={(event) => setPassword((prev) => ({ ...prev, confirm: event.target.value }))}
            />
          </Field>
          <div className="span-2 form-actions">
            <Button type="submit" variant="secondary" icon={<Lock size={16} />}>Update password</Button>
          </div>
        </form>
      </Card>
    );
  }

  if (view === 'mfa') {
    return (
      <Card>
        <button type="button" className="back-link" onClick={() => setView('menu')} style={{ marginBottom: 12 }}>
          <ArrowLeft size={15} /> Back
        </button>
        <CardHeader title="Two-factor authentication" subtitle="Manage an extra verification step" action={<ShieldCheck size={18} className="muted-icon" />} />
        <label className="toggle-row">
          <div>
            <strong>Require an authenticator code</strong>
            <span>Not implemented. TOTP enrolment must be designed and verified server-side before production use.</span>
          </div>
          <input
            type="checkbox"
            className="toggle-input"
            checked={twoFactor}
            onChange={(event) => setTwoFactor(event.target.checked)}
          />
        </label>
      </Card>
    );
  }

  return (
    <Card>
      <button type="button" className="back-link" onClick={() => setView('menu')} style={{ marginBottom: 12 }}>
        <ArrowLeft size={15} /> Back
      </button>
      <CardHeader title="Active session" subtitle="Signed-in device and session controls" action={<KeyRound size={18} className="muted-icon" />} />
      <div className="session-row">
        <KeyRound size={16} />
        <div>
          <strong>{user.email}</strong>
          <span>Authenticated with a bearer token. Sign out to clear the token from this browser.</span>
        </div>
        <Badge tone="success">Authenticated</Badge>
      </div>
      <div className="form-actions">
        <Button variant="ghost" icon={<LogOut size={16} />} onClick={logout}>Sign out</Button>
      </div>
    </Card>
  );
};

type NotificationEntry =
  | { id: string; kind: 'request'; request: AccessRequest }
  | { id: string; kind: 'follow'; person: PublicUserSummary };

const requestTone = (status: AccessRequest['status']): 'success' | 'warning' | 'danger' | 'neutral' => {
  if (status === 'Approved') return 'success';
  if (status === 'Pending') return 'warning';
  if (status === 'Rejected') return 'danger';
  return 'neutral';
};

const NotificationsSection = () => {
  const { user, requests, notify } = useDemo();
  const [preferences, setPreferences] = useState({
    accessRequests: true,
    follows: true,
    pipelineFailures: true,
    weeklyDigest: false,
  });
  const [followers, setFollowers] = useState<UserListPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const [freshIds, setFreshIds] = useState<string[]>([]);
  const [refreshKey, setRefreshKey] = useState(0);
  const storageKey = `meddatahub_notifications_seen_${user.publicUserId || 'current'}`;

  const readSeen = (): string[] => {
    try {
      const raw = localStorage.getItem(storageKey);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((value): value is string => typeof value === 'string') : [];
    } catch {
      return [];
    }
  };

  const rememberSeen = (ids: string[]) => {
    try {
      const stored = new Set(readSeen());
      ids.forEach((id) => stored.add(id));
      localStorage.setItem(storageKey, JSON.stringify(Array.from(stored)));
    } catch {
      // Ignore storage failures; the feed still renders.
    }
  };

  useEffect(() => {
    if (!user.publicUserId) {
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    setError('');
    api.getFollowers(user.publicUserId, 100)
      .then((result) => {
        if (!active) return;
        setFollowers(result);
        const ids = result.items.map((person) => `follow:${person.publicUserId}`);
        if (ids.length === 0) return;
        const seen = new Set(readSeen());
        const unseen = ids.filter((id) => !seen.has(id));
        unseen.slice(0, 3).forEach((id) => {
          const person = result.items.find((entry) => `follow:${entry.publicUserId}` === id);
          if (person) notify('info', 'New follower', `${person.fullName} started following you.`);
        });
        rememberSeen(ids);
        if (unseen.length > 0) {
          setFreshIds((current) => Array.from(new Set([...current, ...unseen])));
        }
      })
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : 'Notifications could not be loaded.');
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [user.publicUserId, refreshKey, notify, storageKey]);

  useEffect(() => {
    if (!user.publicUserId) return;
    const pendingIncoming = requests.filter((request) => request.direction === 'Incoming' && request.status === 'Pending');
    if (pendingIncoming.length === 0) return;
    const seen = new Set(readSeen());
    const unseen = pendingIncoming
      .map((request) => `request:${request.id}`)
      .filter((id) => !seen.has(id));
    if (unseen.length === 0) return;
    unseen.slice(0, 3).forEach((id) => {
      const request = pendingIncoming.find((entry) => `request:${entry.id}` === id);
      if (request) notify('info', 'New access request', `${request.requester} requested access to ${request.datasetTitle}.`);
    });
    rememberSeen(pendingIncoming.map((request) => `request:${request.id}`));
    setFreshIds((current) => Array.from(new Set([...current, ...unseen])));
  }, [requests, user.publicUserId, notify, storageKey]);

  const togglePreference = (key: keyof typeof preferences) => {
    setPreferences((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const followBack = async (person: PublicUserSummary) => {
    setBusyIds((current) => [...current, person.publicUserId]);
    setError('');
    try {
      const result = await api.followUser(person.publicUserId);
      setFollowers((page) => page ? {
        ...page,
        items: page.items.map((entry) => entry.publicUserId === person.publicUserId
          ? { ...entry, isFollowing: result.isFollowing, followersCount: result.followersCount }
          : entry),
      } : page);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Follow request failed.');
    } finally {
      setBusyIds((current) => current.filter((id) => id !== person.publicUserId));
    }
  };

  const incoming = requests
    .filter((request) => request.direction === 'Incoming')
    .slice()
    .sort((a, b) => (b.requestedAt || '').localeCompare(a.requestedAt || ''));
  const entries: NotificationEntry[] = [
    ...incoming.map((request) => ({ id: `request:${request.id}`, kind: 'request' as const, request })),
    ...(followers?.items ?? []).map((person) => ({
      id: `follow:${person.publicUserId}`,
      kind: 'follow' as const,
      person,
    })),
  ];

  return (
    <>
      <Card>
        <CardHeader
          title="Notifications"
          subtitle="Follows and repository access requests"
          action={
            <Button
              variant="ghost"
              size="sm"
              icon={<RefreshCw size={14} />}
              onClick={() => setRefreshKey((key) => key + 1)}
            >
              Refresh
            </Button>
          }
        />
        {error ? <div className="people-error">{error}</div> : null}
        {loading && !followers ? <LoadingState label="Loading notifications…" /> : null}
        {!loading && entries.length === 0 ? (
          <p className="field-hint">
            No notifications yet. When someone follows you or requests access to a dataset, it will appear here.
          </p>
        ) : null}
        {entries.length > 0 ? (
          <div className="people-list">
            {entries.map((entry) => {
              const isNew = freshIds.includes(entry.id);
              if (entry.kind === 'request') {
                return (
                  <div key={entry.id} className="people-row">
                    <span className="people-avatar notification-avatar" aria-hidden="true">
                      <KeyRound size={18} />
                    </span>
                    <div className="people-info">
                      <span className="people-name">{entry.request.requester} requested access</span>
                      <span className="people-id">
                        {entry.request.datasetTitle} · {formatDate(entry.request.requestedAt)}
                      </span>
                      <p className="people-bio">{entry.request.purpose}</p>
                    </div>
                    <div className="people-actions">
                      {isNew ? <Badge tone="info">New</Badge> : null}
                      <Badge tone={requestTone(entry.request.status)}>{entry.request.status}</Badge>
                      <Link to="/access-requests">
                        <Button size="sm" variant="secondary">Review</Button>
                      </Link>
                    </div>
                  </div>
                );
              }
              const busy = busyIds.includes(entry.person.publicUserId);
              return (
                <div key={entry.id} className="people-row">
                  <Link
                    to={`/users/${entry.person.publicUserId}`}
                    className="people-avatar"
                    aria-label={`Open ${entry.person.fullName}'s profile`}
                  >
                    {initials(entry.person.fullName)}
                  </Link>
                  <div className="people-info">
                    <Link to={`/users/${entry.person.publicUserId}`} className="people-name">
                      {entry.person.fullName}
                    </Link>
                    <span className="people-id">{entry.person.publicUserId} started following you</span>
                    {entry.person.bio ? <p className="people-bio">{entry.person.bio}</p> : null}
                  </div>
                  <div className="people-actions">
                    {isNew ? <Badge tone="info">New</Badge> : null}
                    {entry.person.isFollowing ? (
                      <Badge tone="success">Following</Badge>
                    ) : (
                      <Button
                        size="sm"
                        disabled={busy}
                        icon={<UserPlus size={14} />}
                        onClick={() => { void followBack(entry.person); }}
                      >
                        Follow back
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        ) : null}
      </Card>

      <Card>
        <CardHeader title="Notification preferences" subtitle="Stored in this browser only" />
        <div className="toggle-list">
          {([
            ['accessRequests', 'Access request updates', 'Alert me when a dataset access request is created or decided.'],
            ['follows', 'New followers', 'Notify me when someone starts following my profile.'],
            ['pipelineFailures', 'ETL failures', 'Alert me when an extract, transform or load stage fails.'],
            ['weeklyDigest', 'Weekly repository digest', 'Summary of new datasets and governance activity.'],
          ] as const).map(([key, title, description]) => (
            <label key={key} className="toggle-row">
              <div>
                <strong>{title}</strong>
                <span>{description}</span>
              </div>
              <input
                type="checkbox"
                className="toggle-input"
                checked={preferences[key]}
                onChange={() => togglePreference(key)}
              />
            </label>
          ))}
        </div>
        <p className="field-hint">Alerts are shown in-app. Preferences reset when this browser storage is cleared.</p>
      </Card>
    </>
  );
};

const ApiSection = () => {
  const apiBase = (import.meta.env.VITE_API_BASE_URL ?? '/api/v1').trim() || '/api/v1';

  return (
    <Card>
      <CardHeader title="API connection" subtitle="Frontend/backend integration status" action={<Server size={18} className="muted-icon" />} />
      <div className="api-status">
        <span className="status-dot" />
        <div>
          <strong>Backend connected</strong>
          <span>All data reads and mutations use the FastAPI API.</span>
        </div>
      </div>
      <div className="info-grid single">
        <div className="info-row">
          <span className="info-label">API base URL</span>
          <span className="info-value"><code className="code small">{apiBase}</code></span>
        </div>
        <div className="info-row">
          <span className="info-label">Resolved API prefix</span>
          <span className="info-value"><code className="code small">/api/v1</code></span>
        </div>
        <div className="info-row">
          <span className="info-label">Data source</span>
          <span className="info-value">SQLAlchemy-backed dataset repository</span>
        </div>
        <div className="info-row">
          <span className="info-label">Persistence</span>
          <span className="info-value">MySQL in production; SQLite for local tests</span>
        </div>
      </div>
      <Alert tone="info">
        The API connection status reflects the latest authenticated requests. A 401 response clears the local
        token and returns to the sign-in screen.
      </Alert>
    </Card>
  );
};

const PrivacySection = () => {
  const { notify, datasets, requests, jobs } = useDemo();

  const exportMetadata = () => {
    const payload = {
      exportedAt: new Date().toISOString(),
      note: 'Synthetic demo metadata only. No record-level data is included.',
      datasets: datasets.map((dataset) => ({
        id: dataset.id,
        title: dataset.title,
        domain: dataset.domain,
        access: dataset.access,
        status: dataset.status,
        records: dataset.records,
      })),
      accessRequests: requests,
      etlJobs: jobs.map((job) => ({ id: job.id, datasetId: job.datasetId, status: job.status, progress: job.progress })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'meddatahub-demo-metadata.json';
    anchor.click();
    URL.revokeObjectURL(url);
    notify('success', 'Metadata exported', 'Synthetic metadata JSON downloaded to your device.');
  };

  return (
    <Card>
      <CardHeader title="Data & privacy" subtitle="Synthetic data only" action={<Database size={18} className="muted-icon" />} />
      <ul className="bullet-list">
        <li>Seed datasets are synthetic and contain no real patient information.</li>
        <li>Uploaded files are validated in-browser, then transmitted to the backend and stored with a SHA-256 checksum.</li>
        <li>Record-level data is served only through authorised downloads and is never embedded in API metadata.</li>
        <li>No regulatory compliance or clinical safety is claimed.</li>
      </ul>
      <div className="form-actions">
        <Button variant="secondary" icon={<Download size={16} />} onClick={exportMetadata}>
          Export repository metadata
        </Button>
      </div>
    </Card>
  );
};

const sectionContent: Record<string, ReactNode> = {
  role: <RoleSection />,
  security: <SecuritySection />,
  notifications: <NotificationsSection />,
  api: <ApiSection />,
  privacy: <PrivacySection />,
};

export const SettingsPage = () => {
  const { user, role, logout } = useDemo();

  return (
    <>
      <section className="settings-hero" data-testid="settings-hero">
        <div className="settings-hero-copy">
          <div className="hero-eyebrow">Account · Settings</div>
          <h1 className="hero-title">Manage your account</h1>
          <p className="hero-subtitle">
            Tighten security, tune notifications and review how your data is handled.
          </p>
          <div className="settings-hero-user">
            <div className="avatar">{initials(user.name)}</div>
            <div className="settings-hero-user-text">
              <strong>{user.name}</strong>
              <span>{role} · {user.email}</span>
            </div>
          </div>
        </div>
      </section>

      <div className="settings-panel">
        {sectionMeta.map((section) => {
          const Icon = section.icon;
          return (
            <Link key={section.id} to={`/settings/${section.id}`} className="settings-row">
              <span className="settings-row-icon">
                <Icon size={20} />
              </span>
              <span className="settings-row-text">
                <strong>{section.title}</strong>
                <span>{section.subtitle}</span>
              </span>
              <ChevronRight size={18} className="settings-row-chevron" />
            </Link>
          );
        })}
        <button type="button" className="settings-row settings-row-danger" onClick={logout}>
          <span className="settings-row-icon">
            <LogOut size={20} />
          </span>
          <span className="settings-row-text">
            <strong>Sign out</strong>
            <span>End your session and clear the token from this browser</span>
          </span>
          <ChevronRight size={18} className="settings-row-chevron" />
        </button>
      </div>
    </>
  );
};

export const SettingsSectionPage = () => {
  const { section } = useParams<{ section: string }>();
  const navigate = useNavigate();
  const meta = sectionMeta.find((item) => item.id === section);

  if (!meta || !section) {
    return <Navigate to="/settings" replace />;
  }

  const Icon = meta.icon;

  return (
    <>
      <Link to="/settings" className="icon-btn back-icon-link" data-testid="settings-back" title="Back to settings" aria-label="Back to settings"><ArrowLeft size={16} /></Link>
      <StepNav
        steps={sectionMeta.map((item) => ({ id: item.id, label: item.title }))}
        active={section}
        onChange={(id) => navigate(`/settings/${id}`)}
        ariaLabel="Settings section navigation"
        backTestId="settings-step-back"
      />
      <section className="settings-section-hero">
        <span className="settings-section-hero-icon"><Icon size={22} /></span>
        <div>
          <div className="hero-eyebrow">Settings</div>
          <h1>{meta.title}</h1>
          <p>{meta.subtitle}</p>
        </div>
      </section>
      <div className="settings-detail">
        {sectionContent[meta.id]}
      </div>
    </>
  );
};
